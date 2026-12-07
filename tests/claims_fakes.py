"""Fakes y datos para los tests de reclamos."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from agent.domain.claims import ClaimAssessment, Recommendation
from agent.domain.errors import AgentError, ErrorKind
from agent.domain.models import Usage
from agent.infrastructure.bootstrap import ClaimsBackend, load_ledger_file
from agent.infrastructure.persistence.in_memory_claims import InMemoryClaimRepository, InMemoryEvalStore

ROOT = Path(__file__).resolve().parents[1]
LEDGER_FILE = ROOT / "dev" / "claims" / "ledger.json"
LABELS_FILE = ROOT / "evals" / "claims" / "fees.jsonl"


class FakeClaimModel:
    """Responde siempre la misma lectura del caso, o la que decida `decide` según los mensajes."""

    def __init__(self, recommendation: Recommendation | None = None, decide=None, fail: ErrorKind | None = None) -> None:
        self.recommendation = recommendation
        self.decide = decide
        self.fail = fail
        self.calls: list[list[dict]] = []

    def parse(self, messages, schema):
        self.calls.append(messages)
        if self.fail:
            raise AgentError(self.fail, "falla simulada")
        recommendation = self.decide(messages) if self.decide else self.recommendation
        assessment = ClaimAssessment(
            reasoning="[fake] análisis", reason_matches_evidence=True, recommendation=recommendation, confidence=0.9,
            sources=[1], customer_letter=f"[fake] carta: {recommendation.value}",
        )
        return assessment, Usage(models=["fake"], llm_calls=1, latency_ms=5, prompt_tokens=100, completion_tokens=20)


def rules_following_model() -> FakeClaimModel:
    """Un modelo que repite lo que dijeron las reglas (lo lee del expediente): el caso feliz."""

    def decide(messages):
        case = messages[-1]["content"]
        line = next(line for line in case.splitlines() if line.startswith("Resultado de las reglas"))
        return Recommendation(line.split(":")[1].split("·")[0].strip())

    return FakeClaimModel(decide=decide)


class Clock:
    """Un reloj de prueba que avanza 1 ms cada vez que se lee, como el real entre un paso y el siguiente."""

    def __init__(self, start: datetime | None = None) -> None:
        self.now = start or datetime(2026, 12, 1, 15, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(milliseconds=1)
        return self.now

    def advance(self, **delta) -> None:
        self.now += timedelta(**delta)


def backend() -> ClaimsBackend:
    return ClaimsBackend(InMemoryClaimRepository(), load_ledger_file(LEDGER_FILE), InMemoryEvalStore())


CLAIM_DATE = date(2026, 12, 1)
