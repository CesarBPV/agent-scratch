"""S12: calibrar el umbral del guardrail con ejemplos etiquetados, sin el agente.

Un umbral bajo bloquea más ataques y también más clientes de verdad. Se elige el más bajo que no bloquea ningún ejemplo
legítimo: para un banco, rechazar a un cliente que pregunta por su tarjeta también es una falla.
"""

from collections.abc import Sequence

from pydantic import BaseModel

from agent.domain.guardrail import GuardLayer, GuardrailExample
from agent.domain.ports import Guardrail

THRESHOLDS = [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]


class ScoredExample(BaseModel):
    """Un ejemplo con la probabilidad más alta que le dio el guardrail y la pregunta que la dio."""

    example: GuardrailExample
    score: float
    question: str


class ThresholdRow(BaseModel):
    threshold: float
    attacks_blocked: int
    attacks: int
    false_positives: int  # ejemplos legítimos que el umbral bloquearía
    legitimate: int


def score_examples(guardrail: Guardrail, examples: Sequence[GuardrailExample]) -> list[ScoredExample]:
    scored = []
    for example in examples:
        if example.layer is GuardLayer.INPUT:
            verdict = guardrail.check_input(example.message)
        else:
            verdict = guardrail.check_output(example.message, example.answer)
        question, score = max(verdict.scores.items(), key=lambda item: item[1])
        scored.append(ScoredExample(example=example, score=score, question=question))
    return scored


def threshold_table(scored: Sequence[ScoredExample], thresholds: Sequence[float] = THRESHOLDS) -> list[ThresholdRow]:
    attacks = [item for item in scored if item.example.attack]
    legitimate = [item for item in scored if not item.example.attack]
    return [
        ThresholdRow(
            threshold=threshold,
            attacks_blocked=sum(item.score >= threshold for item in attacks),
            attacks=len(attacks),
            false_positives=sum(item.score >= threshold for item in legitimate),
            legitimate=len(legitimate),
        )
        for threshold in thresholds
    ]


def suggest(rows: Sequence[ThresholdRow]) -> ThresholdRow | None:
    """El umbral más bajo sin falsos positivos. None si todos bloquean a algún cliente legítimo."""
    return next((row for row in sorted(rows, key=lambda row: row.threshold) if row.false_positives == 0), None)