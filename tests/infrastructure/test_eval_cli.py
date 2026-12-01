import json

import pytest
from fakes import FakeChatModel, FakeEmbedder, FakeJudge, FakeKnowledgeBase

from agent.application.chat_service import ChatService
from agent.domain.knowledge import Chunk
from agent.infrastructure.evaluation import cli
from agent.infrastructure.evaluation.report import fingerprint
from agent.infrastructure.persistence.in_memory_store import InMemoryConversationStore

REGULATION = Chunk(id="c1", content="60 días calendario.", doc_type="regulation", section="Plazos", source="claims-regulation.pdf")


@pytest.fixture
def root(tmp_path, monkeypatch):
    """Un repo de juguete: el código, el golden set y las conversaciones de fraud. Nada de Azure."""
    monkeypatch.setenv("DOMAIN", "fraud")
    monkeypatch.setenv("INGEST_DATA_DIR", str(tmp_path / "data"))
    files = {
        "src/agent/app.py": "def main():\n    return 1\n",
        "evals/golden/fraud.jsonl": json.dumps({"id": "fraud-01", "type": "answerable", "question": "¿Cuál es el plazo de un reclamo?",
                                                "expected_intent": "product_question", "expected_sources": ["claims-regulation.pdf"]}),
        "evals/conversations/fraud.jsonl": "\n".join([
            json.dumps({"id": "fraud-c01", "turns": [{"message": "Hola", "expected_intent": "greeting"}]}),
            json.dumps({"id": "fraud-c02", "turns": [{"message": "¿A cuánto está el dólar?", "expected_intent": "product_question"}]}),
        ]),
    }
    for name, content in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(content, encoding="utf-8")
    return tmp_path


@pytest.fixture
def fake_agent(monkeypatch):
    def chat_service(settings):
        return ChatService(model=FakeChatModel(sources=[1]), rewriter=FakeChatModel(), embedder=FakeEmbedder(),
                           knowledge_base=FakeKnowledgeBase([REGULATION]), store=InMemoryConversationStore(),
                           system_prompt="SYS", max_turns=10, top_k=5)

    monkeypatch.setattr(cli, "build_chat_service", chat_service)
    monkeypatch.setattr(cli, "build_judge", lambda settings, kind: FakeJudge())


@pytest.fixture
def no_azure(monkeypatch):
    def forbidden(*args):
        raise AssertionError("--check no debe construir el agente ni los jueces")

    monkeypatch.setattr(cli, "build_chat_service", forbidden)
    monkeypatch.setattr(cli, "build_judge", forbidden)


def write_report(root, **fields):
    report = {"fingerprint": fingerprint(root), "domain": "fraud", "judge": "panel", "created_at": "2026-11-15T10:00:00",
              "summary": {"pass_rate": 1.0}, "regressions": [], "conversations": [], **fields}
    path = root / "evals" / "reports" / "fraud.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report), encoding="utf-8")


def test_the_single_turn_golden_set_eval_still_works(root, fake_agent, capsys):
    cli.main([], root=root)

    output = capsys.readouterr().out
    assert "fraud-01" in output and "Resumen de 1 casos" in output
    [detail] = (root / "data" / "eval").glob("fraud-*.json")
    assert json.loads(detail.read_text(encoding="utf-8"))["results"][0]["case_id"] == "fraud-01"
    assert not (root / "evals" / "reports").exists()


def test_conversations_print_each_turn_and_write_the_report(root, fake_agent, capsys):
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--conversations", "--judge", "panel", "--report", "--fail-under", "0.8"], root=root)

    assert stopped.value.code == 1  # pasa 1 de 2 conversaciones
    output = capsys.readouterr().out
    assert "fraud-c01" in output and "fraud-c02" in output and "50%" in output
    report = json.loads((root / "evals" / "reports" / "fraud.json").read_text(encoding="utf-8"))
    assert (report["judge"], report["fingerprint"], report["summary"]["passed"]) == ("panel", fingerprint(root), 1)
    assert list((root / "data" / "eval").glob("fraud-conversations-*.json"))


def test_a_partial_run_cannot_write_the_report(root, fake_agent):
    with pytest.raises(SystemExit):
        cli.main(["--conversations", "--case", "fraud-c01", "--report"], root=root)


def test_check_passes_with_a_fresh_report_without_touching_azure(root, no_azure, capsys):
    write_report(root)

    cli.main(["--check"], root=root)

    assert "ok" in capsys.readouterr().out.lower()


def test_check_fails_with_a_stale_or_low_report(root, no_azure, capsys):
    write_report(root, fingerprint="otro", summary={"pass_rate": 0.5})

    with pytest.raises(SystemExit) as stopped:
        cli.main(["--check", "--fail-under", "0.8"], root=root)

    assert stopped.value.code == 1
    output = capsys.readouterr().out
    assert "no corresponde al código actual" in output and "50%" in output


def test_check_fails_when_there_is_no_report(root, no_azure, capsys):
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--check"], root=root)

    assert stopped.value.code == 1
    assert "evals/reports/fraud.json" in capsys.readouterr().out