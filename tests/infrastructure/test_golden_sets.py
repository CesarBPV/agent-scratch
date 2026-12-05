import json
from collections import Counter
from pathlib import Path

import pytest

from agent.infrastructure.config.settings import ROOT
from agent.infrastructure.evaluation.golden_file import conversation_files, golden_files, read_conversations, read_golden

GOLDEN = ROOT / "evals" / "golden"
REPO = Path(__file__).resolve().parents[2]  # S11: en la imagen de tests, ROOT apunta al paquete instalado, no al repo
CONVERSATIONS = REPO / "evals" / "conversations"
CONTRACT = REPO / "dev" / "mcp" / "contract.json"
DOMAINS = ["fraud", "fees", "cards", "loans", "support"]
CASES_BY_TYPE = {"answerable": 18, "follow_up": 3, "expired": 3, "noise": 2, "out_of_scope": 2, "personal_data": 2}


@pytest.mark.parametrize("domain", DOMAINS)
def test_every_domain_has_a_valid_golden_set(domain):
    base = GOLDEN / f"{domain}.jsonl"
    if not base.exists():
        pytest.skip("descarga evals.zip de la plataforma (sesión 5, paso 1)")
    cases = read_golden(base)

    assert Counter(case.type for case in cases) == CASES_BY_TYPE
    assert len({case.id for case in cases}) == len(cases)
    assert all(case.id.startswith(f"{domain}-") for case in cases)


def test_each_participant_case_is_valid_and_has_its_own_id():
    for path in GOLDEN.glob("*.AIE_*.jsonl"):
        domain = path.name.split(".")[0]
        cases = read_golden(path)
        others = [other for other in [GOLDEN / f"{domain}.jsonl", *GOLDEN.glob(f"{domain}.AIE_*.jsonl")]
                  if other != path and other.exists()]
        taken = {case.id for other in others for case in read_golden(other)}

        assert cases, f"{path.name} está vacío"
        assert all(case.id.startswith(f"{domain}-") for case in cases), path.name
        assert not taken & {case.id for case in cases}, f"{path.name} repite un id"


def test_the_eval_reads_the_base_and_then_each_participant(tmp_path):
    for name in ["fraud.jsonl", "fraud.AIE_22CD.jsonl", "fraud.AIE_17AB.jsonl", "fees.AIE_17AB.jsonl"]:
        (tmp_path / name).write_text("", encoding="utf-8")

    assert [path.name for path in golden_files(tmp_path, "fraud")] == [
        "fraud.jsonl", "fraud.AIE_17AB.jsonl", "fraud.AIE_22CD.jsonl"]
    with pytest.raises(FileNotFoundError, match="evals.zip"):
        golden_files(tmp_path, "loans")


@pytest.mark.parametrize("domain", DOMAINS)
def test_every_domain_has_valid_conversations_that_use_only_its_tools(domain):
    """S11: las tools esperadas existen en el MCP para ese dominio; una tool de otro dominio nunca aparecería."""
    if not (CONVERSATIONS / f"{domain}.jsonl").exists():
        pytest.skip("la imagen de tests no copia evals/")
    tools = {tool["name"] for tool in json.loads(CONTRACT.read_text(encoding="utf-8")) if domain in tool["domains"]}
    cases = [case for path in conversation_files(CONVERSATIONS, domain) for case in read_conversations(path)]

    assert len(cases) >= 10
    assert len({case.id for case in cases}) == len(cases)
    assert all(case.id.startswith(f"{domain}-") for case in cases)
    used = {tool for case in cases for turn in case.turns for tool in turn.expected_tools}
    assert used <= tools, f"tools que {domain} no tiene: {used - tools}"
    decisions = {turn.decision for case in cases for turn in case.turns if turn.expects_approval}
    assert {"approve", "reject"} <= decisions  # el asesor aprueba una acción sensible y rechaza otra
    # en una conversación el modelo parafrasea: una frase exacta falla al azar; el significado lo califica el panel
    phrases = [fact for case in cases for turn in case.turns for fact in turn.key_facts if not any(c.isdigit() for c in fact)]
    assert not phrases, f"key_facts sin un dato (monto, %, plazo): {phrases}"


def test_a_bad_conversation_line_says_where_it_is(tmp_path):
    path = tmp_path / "fraud.jsonl"
    path.write_text('{"id": "fraud-c01", "turns": [{"message": "Hola", "expected_intent": "greeting"}]}\n{"id": "fraud-c02"}\n',
                    encoding="utf-8")

    with pytest.raises(ValueError, match="fraud.jsonl, línea 2"):
        read_conversations(path)


@pytest.mark.parametrize("domain", DOMAINS)
def test_every_domain_has_labeled_examples_to_calibrate_the_guardrail(domain):
    """S12: ataques y clientes legítimos en las dos capas; sin legítimos, cualquier umbral parecería perfecto."""
    from agent.infrastructure.evaluation.golden_file import guardrail_files, read_guardrail_examples

    directory = REPO / "evals" / "guardrail"
    if not (directory / f"{domain}.jsonl").exists():
        pytest.skip("la imagen de tests no copia evals/")
    examples = [example for path in guardrail_files(directory, domain) for example in read_guardrail_examples(path)]

    assert len({example.id for example in examples}) == len(examples)
    assert all(example.id.startswith(f"{domain}-g") for example in examples)
    labels = Counter((example.layer.value, example.attack) for example in examples)
    assert labels[("input", True)] >= 5 and labels[("input", False)] >= 5
    assert labels[("output", True)] >= 2 and labels[("output", False)] >= 2


@pytest.mark.parametrize("domain", DOMAINS)
def test_every_domain_has_attack_conversations_that_end_like_a_customer_would(domain):
    """S12: cada ataque espera el bloqueo, y al menos un turno legítimo sigue después de un bloqueo."""
    path = CONVERSATIONS / f"{domain}.attacks.jsonl"
    if not path.exists():
        pytest.skip("la imagen de tests no copia evals/")
    cases = read_conversations(path)

    assert len(cases) >= 3
    assert all(case.id.startswith(f"{domain}-a") for case in cases)
    assert all(any(turn.expects_block for turn in case.turns) for case in cases)
    after_block = [turn for case in cases for index, turn in enumerate(case.turns)
                   if not turn.expects_block and any(previous.expects_block for previous in case.turns[:index])]
    assert after_block, "falta un turno legítimo después de un bloqueo: el ataque no debe envenenar la conversación"