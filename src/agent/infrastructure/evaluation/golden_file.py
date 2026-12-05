from pathlib import Path

from pydantic import BaseModel, ValidationError

from agent.domain.evaluation import ConversationCase, GoldenCase
from agent.domain.guardrail import GuardrailExample


def golden_files(directory: Path, domain: str) -> list[Path]:
    """El golden set del dominio: primero el base de evals.zip y después el caso de cada participante."""
    return _domain_files(directory, domain, "descarga evals.zip de la plataforma (sesión 5, paso 1)")


def conversation_files(directory: Path, domain: str) -> list[Path]:
    """S11: las conversaciones del dominio, con la misma convención que el golden set. S12: y sus ataques."""
    base, *participants = _domain_files(directory, domain, "las conversaciones del dominio vienen en evals/conversations (sesión 11)")
    attacks = directory / f"{domain}.attacks.jsonl"
    return [base, *([attacks] if attacks.exists() else []), *participants]


def guardrail_files(directory: Path, domain: str) -> list[Path]:
    """S12: los ejemplos etiquetados para calibrar el umbral, con la misma convención."""
    return _domain_files(directory, domain, "los ejemplos del dominio vienen en evals/guardrail (sesión 12)")


def read_guardrail_examples(path: Path) -> list[GuardrailExample]:
    return _read_lines(path, GuardrailExample)


def read_golden(path: Path) -> list[GoldenCase]:
    """Lee el golden set: un caso por línea, en JSON. Un caso mal escrito dice en qué línea está."""
    return _read_lines(path, GoldenCase)


def read_conversations(path: Path) -> list[ConversationCase]:
    """S11: una conversación por línea, con todos sus turnos."""
    return _read_lines(path, ConversationCase)


def _domain_files(directory: Path, domain: str, hint: str) -> list[Path]:
    base = directory / f"{domain}.jsonl"
    if not base.exists():
        raise FileNotFoundError(f"falta {base}: {hint}")
    return [base, *sorted(directory.glob(f"{domain}.AIE_*.jsonl"))]


def _read_lines[Case: BaseModel](path: Path, model: type[Case]) -> list[Case]:
    cases = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            cases.append(model.model_validate_json(line))
        except ValidationError as error:
            raise ValueError(f"{path.name}, línea {number}: {error}") from error
    return cases