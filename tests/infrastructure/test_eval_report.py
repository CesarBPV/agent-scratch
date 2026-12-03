from agent.application.evaluation import summarize_conversations
from agent.domain.evaluation import ConversationResult, TurnResult
from agent.domain.models import Intent, Usage
from agent.infrastructure.evaluation.report import build_report, check_report, fingerprint


def make_root(tmp_path, newline: str = "\n"):
    files = {
        "src/agent/app.py": "def main():\n    return 1\n",
        "src/agent/infrastructure/prompts/fraud.md": "Eres un asesor.\nResponde breve.\n",
        "src/agent/infrastructure/skills/fraud.md": "---\ntools: block_card\n---\n",
        "evals/conversations/fraud.jsonl": '{"id": "fraud-c01"}\n',
    }
    for name, content in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.replace("\n", newline).encode("utf-8"))
    return tmp_path


def result(case_id: str, passed: bool) -> ConversationResult:
    turn = TurnResult(number=1, message="¿Plazo?", answer="60 días.", intent=Intent.PRODUCT_QUESTION, tools=[],
                      pending_action=None, cited_sources=[], intent_ok=True, tools_ok=True, approval_ok=True,
                      sources_ok=passed, facts_ok=None, verdict=None, passed=passed, disputed=False, usage=Usage())
    return ConversationResult(case_id=case_id, turns=[turn], passed=passed, disputed=False)


def report_for(root, results, judge="panel", previous=None):
    return build_report(root, "fraud", judge, results, summarize_conversations(results), previous)


def test_the_fingerprint_is_the_same_on_windows_and_linux_checkouts(tmp_path):
    assert fingerprint(make_root(tmp_path / "lf")) == fingerprint(make_root(tmp_path / "crlf", newline="\r\n"))


def test_the_fingerprint_changes_with_the_code_prompts_and_conversations(tmp_path):
    root = make_root(tmp_path)
    before = fingerprint(root)
    (root / "src/agent/__pycache__").mkdir()
    (root / "src/agent/__pycache__/app.cpython-312.pyc").write_bytes(b"\x00")
    assert fingerprint(root) == before  # lo compilado no cuenta

    for name in ["src/agent/app.py", "src/agent/infrastructure/prompts/fraud.md", "evals/conversations/fraud.jsonl"]:
        (root / name).write_text((root / name).read_text(encoding="utf-8") + "# cambio\n", encoding="utf-8")
        assert fingerprint(root) != before, name
        before = fingerprint(root)


def test_a_fresh_passing_report_has_no_problems(tmp_path):
    root = make_root(tmp_path)
    report = report_for(root, [result("fraud-c01", True), result("fraud-c02", True)])

    assert report["summary"]["pass_rate"] == 1.0
    assert [c["id"] for c in report["conversations"]] == ["fraud-c01", "fraud-c02"]
    assert check_report(report, root, fail_under=0.8) == []


def test_a_report_of_older_code_is_stale(tmp_path):
    root = make_root(tmp_path)
    report = report_for(root, [result("fraud-c01", True)])
    (root / "src/agent/app.py").write_text("def main():\n    return 2\n", encoding="utf-8")

    assert check_report(report, root, fail_under=0.8) == [
        "el reporte no corresponde al código actual: vuelve a correr uv run eval --conversations --report"]


def test_only_the_panel_can_approve_a_deploy(tmp_path):
    root = make_root(tmp_path)

    problems = check_report(report_for(root, [result("fraud-c01", True)], judge="local"), root, fail_under=0.8)

    assert len(problems) == 1 and "panel" in problems[0]


def test_a_pass_rate_below_the_threshold_blocks_the_deploy(tmp_path):
    root = make_root(tmp_path)

    problems = check_report(report_for(root, [result("fraud-c01", True), result("fraud-c02", False)]), root, fail_under=0.8)

    assert len(problems) == 1 and "50%" in problems[0] and "80%" in problems[0]


def test_a_conversation_that_passed_before_and_fails_now_is_a_regression(tmp_path):
    root = make_root(tmp_path)
    previous = report_for(root, [result("fraud-c01", True), result("fraud-c02", False)])

    report = report_for(root, [result("fraud-c01", False), result("fraud-c02", True)], previous=previous)

    assert report["regressions"] == ["fraud-c01"]
    problems = check_report(report, root, fail_under=0.5)
    assert len(problems) == 1 and "fraud-c01" in problems[0]