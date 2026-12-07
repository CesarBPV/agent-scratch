"""Reclamos por comisiones: el expediente del cliente, la evidencia del banco y lo que decide el agente y el analista.

El agente recomienda; el analista decide; el código ejecuta. El modelo nunca calcula el monto a devolver: lo calculan las
reglas del tarifario (claim_rules) y el modelo explica, contrasta con el motivo del cliente y redacta la carta.
"""

from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from agent.domain.guardrail import GuardLayer
from agent.domain.knowledge import Citation
from agent.domain.models import Usage

REFUND_WINDOW_DAYS = 365  # política: se piden devoluciones de cobros de hasta 1 año antes de la solicitud
RESPONSE_BUSINESS_DAYS = 15  # política: la solicitud se responde en un máximo de 15 días hábiles


def _not_blank(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("no puede estar vacío")
    return value


class AccountProduct(StrEnum):
    SIMPLE = "Cuenta Simple"
    SUELDO = "Cuenta Sueldo"
    PREMIUM = "Cuenta Premium"


class CardProduct(StrEnum):
    CLASICA = "Clásica"
    ORO = "Oro"
    PLATINUM = "Platinum"
    SIGNATURE = "Signature"


class FeeConcept(StrEnum):
    """Los conceptos del tarifario que el ledger puede cobrar. Cada uno tiene su fila en el catálogo de tarifas."""

    ACCOUNT_MAINTENANCE = "account_maintenance"
    ATM_OTHER_BANK = "atm_other_bank"
    PROVINCE_TELLER = "province_teller"
    ACCOUNT_PAPER_STATEMENT = "account_paper_statement"
    DEBIT_CARD_REPLACEMENT = "debit_card_replacement"
    CARD_MEMBERSHIP = "card_membership"
    CASH_ADVANCE = "cash_advance"
    CARD_PAPER_STATEMENT = "card_paper_statement"
    CARD_REPLACEMENT = "card_replacement"
    TRANSFER_INTERBANK_DEFERRED = "transfer_interbank_deferred"
    TRANSFER_INTERBANK_IMMEDIATE = "transfer_interbank_immediate"
    TRANSFER_INTERBANK_TELLER = "transfer_interbank_teller"
    ITF = "itf"
    BANK_LETTER = "bank_letter"


class FeeStatus(StrEnum):
    CHARGED = "charged"
    REFUNDED = "refunded"


class LedgerCustomer(BaseModel):
    """Lo que el core bancario sabe del cliente y que importa para las exoneraciones del tarifario."""

    id: str
    full_name: str
    document_masked: str
    segment: str
    account_product: AccountProduct
    account_masked: str
    card_product: CardProduct | None = None
    card_masked: str | None = None
    paper_statement_opt_in: bool = False  # si el cliente pidió el estado de cuenta físico
    monthly_avg_balance: dict[str, float] = {}  # "YYYY-MM" → saldo promedio de la cuenta en ese mes
    monthly_card_spend: dict[str, float] = {}  # "YYYY-MM" → consumo de la tarjeta de crédito en ese mes
    source: str = "ledger"  # ledger: datos sintéticos en Cosmos; mcp: el cliente también existe en el MCP compartido


class LedgerTransaction(BaseModel):
    """Una operación del cliente. Las comisiones apuntan a la operación que las generó."""

    id: str
    customer_id: str
    date: date
    description: str
    amount: float  # negativo es un cargo
    currency: str = "PEN"
    channel: str
    kind: str  # atm_other_bank, transfer_immediate, payroll_deposit, purchase, ...


class LedgerFee(BaseModel):
    """Una comisión cobrada. Es la evidencia principal de un reclamo."""

    id: str
    customer_id: str
    date: date
    concept: FeeConcept
    description: str
    amount: float
    currency: str = "PEN"
    channel: str = ""
    operation_id: str | None = None  # la operación que generó el cobro, si la hay
    operation_amount: float | None = None  # el monto de esa operación (ITF, disposición de efectivo)
    period: str | None = None  # "YYYY-MM": el mes que cubre un cobro mensual (mantenimiento)
    attributes: dict[str, str] = {}  # datos del cobro que piden algunas reglas, p. ej. {"replacement_reason": "robo"}
    status: FeeStatus = FeeStatus.CHARGED
    refunded_amount: float = 0.0
    source: str = "ledger"  # mcp: también existe en el MCP compartido y su devolución se pide por request_fee_refund


class Recommendation(StrEnum):
    APPROVE = "approve"  # devolver
    REJECT = "reject"  # no procede
    ESCALATE = "escalate"  # un humano debe mirarlo: faltan datos, hay desacuerdo o el texto es sospechoso


class FindingKind(StrEnum):
    DUPLICATE = "duplicate"  # la misma comisión se cobró dos veces por la misma operación
    TARIFF_MISMATCH = "tariff_mismatch"  # el monto no es el del tarifario vigente en la fecha del cobro
    EXEMPT = "exempt"  # el cliente cumplía la condición de exoneración
    NOT_REQUESTED = "not_requested"  # servicio que el cliente no solicitó
    NOT_APPLICABLE_TAX = "not_applicable_tax"  # ITF retenido en una operación no afecta
    NOT_A_BANK_FEE = "not_a_bank_fee"  # el ITF es un impuesto, no una comisión: el banco no lo devuelve si se aplicó bien
    OUT_OF_WINDOW = "out_of_window"  # cobro de hace más de 1 año
    ALREADY_REFUNDED = "already_refunded"
    CORRECT_CHARGE = "correct_charge"  # el cobro corresponde al tarifario
    UNKNOWN_TARIFF = "unknown_tariff"  # no hay fila del tarifario para el concepto en esa fecha
    FEE_NOT_FOUND = "fee_not_found"
    SUSPICIOUS_TEXT = "suspicious_text"  # el guardrail marcó el texto del cliente


REFUNDABLE_FINDINGS = {
    FindingKind.DUPLICATE,
    FindingKind.TARIFF_MISMATCH,
    FindingKind.EXEMPT,
    FindingKind.NOT_REQUESTED,
    FindingKind.NOT_APPLICABLE_TAX,
}
BLOCKING_FINDINGS = {FindingKind.OUT_OF_WINDOW, FindingKind.ALREADY_REFUNDED}
ESCALATION_FINDINGS = {FindingKind.UNKNOWN_TARIFF, FindingKind.FEE_NOT_FOUND, FindingKind.SUSPICIOUS_TEXT}


class Finding(BaseModel):
    """Un resultado de las reglas del tarifario: qué encontró, cuánto se devolvería y qué documento lo respalda."""

    kind: FindingKind
    detail: str
    refundable_amount: float = 0.0
    source: str | None = None  # documento del corpus que respalda la regla


class RuleOutcome(BaseModel):
    """Lo que deciden las reglas deterministas, antes del modelo."""

    recommendation: Recommendation
    refund_amount: float
    findings: list[Finding]
    expected_amount: float | None = None  # lo que debió cobrarse según el tarifario de la fecha


class ClaimAssessment(BaseModel):
    """Structured output del modelo: su lectura del caso. El razonamiento va primero: piensa antes de decidir."""

    model_config = ConfigDict(extra="forbid")

    reasoning: str = Field(
        description="Análisis para el analista en 3 a 5 frases: qué reclama el cliente, qué muestra la evidencia, qué "
        "dicen las reglas y el tarifario, y por qué recomiendas lo que recomiendas."
    )
    reason_matches_evidence: bool = Field(
        description="true si lo que cuenta el cliente es coherente con la evidencia del banco."
    )
    recommendation: Recommendation = Field(description="approve, reject o escalate.")
    confidence: float = Field(description="De 0 a 1: qué tan seguro estás de la recomendación.")
    sources: list[int] = Field(description="Números de los fragmentos del tarifario que respaldan tu análisis.")
    customer_letter: str = Field(
        description="Respuesta al cliente en español, cordial y breve (4 a 6 frases), firmada por 'Banco Demo'. Si se "
        "devuelve, di el monto y que se abona en 2 días hábiles; si no, explica el motivo con el tarifario."
    )


class ContextFragment(BaseModel):
    """Un fragmento del tarifario que vio el modelo: se guarda para el analista y para el juez de la evaluación online."""

    source: str
    section: str
    content: str
    chunk_id: str = ""


class ClaimDecision(BaseModel):
    """La recomendación del agente sobre un reclamo, con todo lo necesario para auditarla."""

    recommendation: Recommendation
    refund_amount: float
    currency: str = "PEN"
    confidence: float
    findings: list[Finding]
    reasoning: str
    customer_letter: str
    citations: list[Citation] = []
    context: list[ContextFragment] = []
    rules_recommendation: Recommendation
    llm_recommendation: Recommendation | None = None  # None: el modelo no se llamó (guardrail o falta de evidencia)
    agreement: bool  # reglas y modelo coinciden
    reason_matches_evidence: bool | None = None
    expected_amount: float | None = None
    blocked: GuardLayer | None = None
    usage: Usage = Usage()
    duration_ms: int = 0  # todo el análisis: evidencia, reglas, búsqueda, modelo y guardrail
    agent_version: str = ""
    analyzed_at: datetime | None = None
    trace_id: str = ""  # operation_Id en App Insights


class ClaimStatus(StrEnum):
    RECEIVED = "received"  # en cola para el agente
    ANALYZING = "analyzing"  # el agente lo tomó
    PENDING_REVIEW = "pending_review"  # el agente recomendó; espera al analista
    APPROVED = "approved"  # el analista aprobó; falta ejecutar la devolución
    REFUNDED = "refunded"  # devolución ejecutada
    REJECTED = "rejected"
    ESCALATED = "escalated"  # pasa a un especialista
    FAILED = "failed"  # el agente falló todos los intentos; el analista puede reintentar


OPEN_STATUSES = {ClaimStatus.RECEIVED, ClaimStatus.ANALYZING, ClaimStatus.PENDING_REVIEW, ClaimStatus.APPROVED,
                 ClaimStatus.FAILED}


class ReviewAction(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    ESCALATE = "escalate"


class Review(BaseModel):
    """La decisión del analista. agreed_with_ai alimenta la evaluación online: cada revisión es una etiqueta gratis."""

    analyst: str
    action: ReviewAction
    refund_amount: float = 0.0
    note: str = ""
    customer_letter: str = ""  # la carta final (la del agente, editada o no)
    reviewed_at: datetime
    agreed_with_ai: bool | None = None  # None: no había recomendación
    amount_edited: bool = False


class Resolution(BaseModel):
    """Lo que pasó en el banco al ejecutar la devolución."""

    refund_id: str
    amount: float
    channel: str  # ledger o mcp
    executed_at: datetime


class Claim(BaseModel):
    """El expediente de un reclamo."""

    id: str
    customer_id: str
    fee_id: str
    reason: Annotated[str, AfterValidator(_not_blank)]
    channel: str = "app"
    status: ClaimStatus = ClaimStatus.RECEIVED
    created_at: datetime
    updated_at: datetime
    due_on: date
    attempts: int = 0
    last_error: str = ""
    analysis_started_at: datetime | None = None
    decision: ClaimDecision | None = None
    review: Review | None = None
    resolution: Resolution | None = None
    # snapshot para listar sin leer el ledger: concepto y monto del cobro reclamado
    fee_description: str = ""
    fee_amount: float = 0.0
    fee_date: date | None = None
    customer_name: str = ""
    etag: str | None = Field(default=None, exclude=True)  # control de concurrencia optimista; no se guarda


class EventKind(StrEnum):
    SUBMITTED = "submitted"
    QUEUED = "queued"
    ANALYSIS_STARTED = "analysis_started"
    GUARDRAIL = "guardrail"
    EVIDENCE = "evidence"
    RULES = "rules"
    RETRIEVAL = "retrieval"
    LLM = "llm"
    DECISION = "decision"
    ANALYSIS_FAILED = "analysis_failed"
    REVIEW = "review"
    REFUND = "refund"
    LETTER = "letter"


class CaseEvent(BaseModel):
    """Un paso del expediente: la línea de tiempo que ve el analista apenas ocurre (App Insights tarda minutos)."""

    id: str
    claim_id: str
    at: datetime
    kind: EventKind
    summary: str
    duration_ms: int = 0
    data: dict[str, Any] = {}


class Analysis(BaseModel):
    """Lo que devuelve el analizador: la decisión y los pasos que la explican."""

    decision: ClaimDecision
    events: list[CaseEvent]


def add_business_days(start: date, days: int) -> date:
    """Días hábiles: de lunes a viernes. ponytail: sin feriados; con un calendario del banco, restarlos aquí."""
    current, added = start, 0
    while added < days:
        current += timedelta(days=1)
        if current.weekday() < 5:
            added += 1
    return current


def business_days_between(start: date, end: date) -> int:
    """Días hábiles desde start hasta end; negativo si end ya pasó."""
    if end < start:
        return -business_days_between(end, start)
    days, current = 0, start
    while current < end:
        current += timedelta(days=1)
        if current.weekday() < 5:
            days += 1
    return days


# --- evaluación de reclamos -------------------------------------------------------------------------------------------


class LabeledClaim(BaseModel):
    """Un caso etiquetado: un reclamo sobre el ledger sintético y lo que debe recomendar el agente."""

    model_config = ConfigDict(extra="forbid")

    id: str
    scenario: str  # qué anomalía plantó el ledger, en una frase
    customer_id: str
    fee_id: str
    reason: str
    claim_date: date
    expected_recommendation: Recommendation
    expected_amount: float = 0.0
    expected_findings: list[FindingKind] = []
    tags: list[str] = []


class EvalKind(StrEnum):
    OFFLINE = "offline"  # el set etiquetado contra el agente, sin tocar casos reales
    ONLINE = "online"  # los casos reales revisados: acuerdo con el analista y nota del juez


class EvalTrigger(StrEnum):
    MANUAL = "manual"
    SCHEDULED = "scheduled"


class EvalStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class EvalRun(BaseModel):
    id: str
    kind: EvalKind
    trigger: EvalTrigger
    status: EvalStatus = EvalStatus.QUEUED
    requested_by: str = ""
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    total: int = 0
    done: int = 0
    agent_url: str = ""
    agent_version: str = ""
    model: str = ""
    metrics: dict[str, float] = {}
    breakdown: dict[str, dict[str, float]] = {}  # por escenario o por recomendación
    regressions: list[str] = []  # casos que pasaban en la corrida anterior y ahora fallan
    error: str = ""


class EvalCaseResult(BaseModel):
    """Una fila de una corrida: lo esperado contra lo que hizo el agente (offline) o el analista (online)."""

    id: str
    run_id: str
    case_id: str
    scenario: str = ""
    expected_recommendation: Recommendation | None = None
    actual_recommendation: Recommendation | None = None
    expected_amount: float | None = None
    actual_amount: float | None = None
    expected_findings: list[FindingKind] = []
    actual_findings: list[FindingKind] = []
    recommendation_ok: bool | None = None
    amount_ok: bool | None = None
    findings_ok: bool | None = None
    agreement: bool | None = None  # reglas contra modelo (offline) o agente contra analista (online)
    groundedness: float | None = None  # juez, 1 a 5
    judge_reasoning: str = ""
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    passed: bool = False
    error: str = ""


class EvalSchedule(BaseModel):
    """Cuándo corre sola la evaluación. La guarda el backoffice; el scheduler local la lee."""

    offline_enabled: bool = True
    offline_time: str = "02:00"  # HH:MM, hora local de la máquina que corre el scheduler
    online_enabled: bool = True
    online_time: str = "02:30"
    online_window_days: int = Field(7, ge=1, le=90)
    online_judge_sample: int = Field(10, ge=0, le=50)
    last_offline: date | None = None
    last_online: date | None = None
    etag: str | None = Field(default=None, exclude=True)
