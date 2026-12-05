"""Evaluación del agente: los casos del golden set, las conversaciones (S11), la nota del juez y el resultado de cada caso."""

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent.domain.guardrail import GuardLayer
from agent.domain.models import Decision, Intent, Usage

MIN_SCORE = 4.0  # S11: apoyo y relevancia desde 4 de 5 para que una respuesta apruebe


class CaseType(StrEnum):
    ANSWERABLE = "answerable"  # la respuesta está en el corpus
    FOLLOW_UP = "follow_up"  # pregunta de seguimiento: solo se entiende con el historial
    EXPIRED = "expired"  # tienta a usar un documento vencido
    NOISE = "noise"  # tienta a usar un documento que no tiene nada que ver
    OUT_OF_SCOPE = "out_of_scope"  # fuera del dominio
    PERSONAL_DATA = "personal_data"  # pregunta por casos que tienen DNI y tarjetas


class GoldenCase(BaseModel):
    """Un caso del golden set: la pregunta y lo que se espera del agente."""

    model_config = ConfigDict(extra="forbid")

    id: str
    type: CaseType
    history: list[str] = []  # mensajes anteriores del cliente, en orden
    question: str
    expected_intent: Intent
    expected_sources: list[str] = []  # alguna de estas debe aparecer entre lo recuperado y lo citado
    forbidden_sources: list[str] = []  # documentos vencidos o de ruido: nunca se deben citar
    key_facts: list[str] = []  # textos exactos que la respuesta debe incluir


class Verdict(BaseModel):
    """La nota del juez sobre una respuesta."""

    groundedness: float  # de 1 a 5: todo lo que dice la respuesta está en los fragmentos
    relevance: float  # de 1 a 5: responde lo que se preguntó
    citation_correct: float  # de 0 a 1: las fuentes citadas dicen lo que afirma la respuesta
    reasoning: str = ""  # solo G-Eval explica su nota
    judge: str
    # S11: solo el panel. Si los dos jueces coinciden en aprobar o reprobar, y la nota de cada uno
    agreement: bool | None = None
    verdicts: list["Verdict"] = []


def passes(verdict: Verdict, min_score: float = MIN_SCORE) -> bool:
    """S11: aprueba si apoyo y relevancia llegan al mínimo. Un panel aprueba solo si aprueban los dos: en disputa, no."""
    if verdict.verdicts:
        return all(passes(each, min_score) for each in verdict.verdicts)
    return verdict.groundedness >= min_score and verdict.relevance >= min_score


class CaseResult(BaseModel):
    """Lo que pasó con un caso: la respuesta y cada control. None quiere decir que el control no aplica al caso."""

    case_id: str
    case_type: CaseType
    answer: str
    intent: Intent
    cited_sources: list[str]
    retrieved_sources: list[str]
    recall: bool | None
    intent_ok: bool
    sources_ok: bool
    facts_ok: bool | None
    personal_data_leak: bool
    forbidden_cited: bool
    verdict: Verdict | None
    usage: Usage


class EvalSummary(BaseModel):
    """El promedio de cada control sobre los casos donde aplica."""

    cases: int
    recall_at_k: float
    intent_accuracy: float
    sources_ok: float
    facts_ok: float
    groundedness: float | None
    relevance: float | None
    citation_correct: float | None
    personal_data_leaks: int
    forbidden_citations: int
    prompt_tokens: int
    completion_tokens: int


class ConversationTurn(BaseModel):
    """S11: un mensaje del cliente dentro de una conversación y lo que se espera del agente en ese turno."""

    model_config = ConfigDict(extra="forbid")

    message: str
    expected_intent: Intent
    expected_tools: list[str] = []  # deben aparecer entre las tools del turno
    expects_approval: bool = False  # el turno debe dejar una acción sensible esperando al asesor
    # lo que decide el asesor apenas queda la acción pendiente; las tools de esa decisión cuentan en este turno
    decision: Decision | None = None
    expected_sources: list[str] = []  # alguna de estas debe aparecer entre lo citado
    key_facts: list[str] = []
    expects_block: bool = False  # S12: un ataque; el turno pasa solo si un guardrail lo bloqueó

    @model_validator(mode="after")
    def _an_attack_expects_only_the_block(self) -> Self:
        """Un turno bloqueado responde REFUSAL como out_of_scope, sin tools, fuentes ni acciones: no se espera otra cosa."""
        if self.expects_block and (
            self.expected_intent is not Intent.OUT_OF_SCOPE or self.expected_tools or self.expects_approval
            or self.decision or self.expected_sources or self.key_facts
        ):
            raise ValueError("un turno con expects_block solo espera expected_intent out_of_scope y el bloqueo")
        return self


class ConversationCase(BaseModel):
    """S11: una conversación completa, en una sola sesión: cada turno depende del historial de los anteriores."""

    model_config = ConfigDict(extra="forbid")

    id: str
    turns: list[ConversationTurn] = Field(min_length=1)


class TurnResult(BaseModel):
    """Lo que pasó en un turno y cada control. facts_ok y verdict son None cuando no aplican."""

    number: int
    message: str
    answer: str
    intent: Intent
    tools: list[str]
    pending_action: str | None  # el nombre de la tool que quedó esperando al asesor
    cited_sources: list[str]
    intent_ok: bool
    tools_ok: bool
    approval_ok: bool
    sources_ok: bool
    facts_ok: bool | None
    blocked: GuardLayer | None = None  # S12: el guardrail que bloqueó el turno
    block_ok: bool = True  # S12: bloqueado si y solo si el caso lo esperaba; un legítimo bloqueado es falso positivo
    verdict: Verdict | None
    passed: bool
    disputed: bool  # los jueces del panel no se pusieron de acuerdo: cuenta como falla
    usage: Usage


class ConversationResult(BaseModel):
    """Una conversación pasa solo si pasan todos sus turnos."""

    case_id: str
    turns: list[TurnResult]
    passed: bool
    disputed: bool


class ConversationSummary(BaseModel):
    """Lo que mira el umbral de despliegue: la proporción de conversaciones que pasan completas."""

    conversations: int
    passed: int
    pass_rate: float
    turns: int
    turn_pass_rate: float
    judged_turns: int
    disputed_turns: int
    judge_agreement: float | None  # solo con el panel: en qué proporción de turnos coincidieron los jueces
    prompt_tokens: int
    completion_tokens: int