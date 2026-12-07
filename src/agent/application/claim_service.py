"""El ciclo de vida de un reclamo: quién puede moverlo, desde qué estado y qué queda registrado.

received ─▶ analyzing ─▶ pending_review ─▶ approved ─▶ refunded
   ▲            │                 ├──────▶ rejected
   └── retry ───┤ (falla)         └──────▶ escalated ─▶ (approved | rejected)
                └──▶ failed (agotó los intentos) ─▶ el analista reintenta o decide sin el agente

Cada transición lee el expediente y lo guarda con su etag: si otro proceso lo cambió en el medio, CONFLICT. Así dos
workers nunca analizan el mismo reclamo y un doble clic del analista no ejecuta dos devoluciones.
"""

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from agent.application.claim_analysis import ClaimAnalyzer
from agent.domain.claims import (
    OPEN_STATUSES,
    RESPONSE_BUSINESS_DAYS,
    Analysis,
    CaseEvent,
    Claim,
    ClaimStatus,
    EventKind,
    FeeStatus,
    Recommendation,
    Review,
    ReviewAction,
    add_business_days,
)
from agent.domain.errors import AgentError, ErrorKind
from agent.domain.ports import ClaimRepository, FeeLedger, RefundGateway

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
ANALYSIS_LEASE = timedelta(minutes=10)  # un análisis que no terminó en este tiempo se considera abandonado
REVIEW_VERB = {ReviewAction.APPROVE: "aprobó la devolución de", ReviewAction.REJECT: "rechazó el reclamo",
               ReviewAction.ESCALATE: "escaló el reclamo a un especialista"}
REVIEWABLE = {ClaimStatus.PENDING_REVIEW, ClaimStatus.ESCALATED, ClaimStatus.FAILED}
REVIEW_STATUS = {ReviewAction.APPROVE: ClaimStatus.APPROVED, ReviewAction.REJECT: ClaimStatus.REJECTED,
                 ReviewAction.ESCALATE: ClaimStatus.ESCALATED}
AGREES = {ReviewAction.APPROVE: Recommendation.APPROVE, ReviewAction.REJECT: Recommendation.REJECT,
          ReviewAction.ESCALATE: Recommendation.ESCALATE}


class ClaimWorkflow:
    def __init__(
        self,
        claims: ClaimRepository,
        ledger: FeeLedger,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        max_attempts: int = MAX_ATTEMPTS,
        lease: timedelta = ANALYSIS_LEASE,
    ) -> None:
        self.claims = claims
        self.ledger = ledger
        self.clock = clock
        self.max_attempts = max_attempts
        self.lease = lease

    # --- cliente ------------------------------------------------------------------------------------------------------

    def submit(self, customer_id: str, fee_id: str, reason: str, channel: str = "app") -> Claim:
        customer = self.ledger.customer(customer_id)
        fee = self.ledger.fee(customer_id, fee_id)
        if customer is None or fee is None:
            raise AgentError(ErrorKind.INVALID_REQUEST, f"la comisión {fee_id} no es del cliente {customer_id}")
        if fee.status is FeeStatus.REFUNDED:
            raise AgentError(ErrorKind.CONFLICT, f"la comisión {fee_id} ya fue devuelta")
        open_claims = [claim for claim in self.claims.find(OPEN_STATUSES, customer_id=customer_id) if claim.fee_id == fee_id]
        if open_claims:
            raise AgentError(ErrorKind.CONFLICT, f"ya hay un reclamo abierto por {fee_id}: {open_claims[0].id}")
        now = self.clock()
        claim = Claim(
            id=f"CLM-{now:%y%m%d}-{uuid4().hex[:5].upper()}", customer_id=customer_id, fee_id=fee_id, reason=reason,
            channel=channel, created_at=now, updated_at=now, due_on=add_business_days(now.date(), RESPONSE_BUSINESS_DAYS),
            fee_description=fee.description, fee_amount=fee.amount, fee_date=fee.date, customer_name=customer.full_name,
        )
        claim = self.claims.create(claim)
        self.event(claim.id, EventKind.SUBMITTED, f"Reclamo registrado por {channel}: {fee.description} S/ {fee.amount:.2f}",
                    {"channel": channel, "due_on": claim.due_on.isoformat()})
        return claim

    # --- agente -------------------------------------------------------------------------------------------------------

    def begin_analysis(self, claim_id: str) -> Claim:
        """El agente toma el reclamo. CONFLICT si otro lo tiene, ya se analizó o agotó los intentos."""
        claim = self.get(claim_id)
        now = self.clock()
        leased = (claim.status is ClaimStatus.ANALYZING and claim.analysis_started_at is not None
                  and now - claim.analysis_started_at < self.lease)
        if claim.status not in (ClaimStatus.RECEIVED, ClaimStatus.ANALYZING) or leased:
            raise AgentError(ErrorKind.CONFLICT, f"el reclamo {claim_id} está {claim.status.value}: no se analiza")
        claim = claim.model_copy(update={"status": ClaimStatus.ANALYZING, "analysis_started_at": now,
                                         "attempts": claim.attempts + 1, "updated_at": now})
        claim = self.claims.save(claim)
        self.event(claim_id, EventKind.ANALYSIS_STARTED, f"Comenzó el análisis (intento {claim.attempts})",
                    {"attempt": claim.attempts})
        return claim

    def complete_analysis(self, claim: Claim, analysis: Analysis) -> Claim:
        if claim.status is not ClaimStatus.ANALYZING:
            raise AgentError(ErrorKind.CONFLICT, f"el reclamo {claim.id} ya no está en análisis")
        claim = claim.model_copy(update={"status": ClaimStatus.PENDING_REVIEW, "decision": analysis.decision,
                                         "last_error": "", "updated_at": self.clock()})
        claim = self.claims.save(claim)
        self.claims.add_events(analysis.events)
        return claim

    def fail_analysis(self, claim_id: str, error: str) -> Claim:
        """Vuelve a la cola si quedan intentos; si no, queda failed para que lo vea un analista."""
        claim = self.get(claim_id)
        if claim.status is not ClaimStatus.ANALYZING:
            return claim
        exhausted = claim.attempts >= self.max_attempts
        status = ClaimStatus.FAILED if exhausted else ClaimStatus.RECEIVED
        claim = self.claims.save(claim.model_copy(update={
            "status": status, "last_error": error[:500], "analysis_started_at": None, "updated_at": self.clock(),
        }))
        self.event(claim_id, EventKind.ANALYSIS_FAILED,
                    f"El análisis falló (intento {claim.attempts} de {self.max_attempts}): {error[:160]}",
                    {"error": error[:500], "attempt": claim.attempts, "final": exhausted})
        return claim

    def stuck(self, older_than: timedelta) -> list[Claim]:
        """Lo que el barrido vuelve a encolar: recibidos que nadie tomó y análisis abandonados."""
        now = self.clock()
        result = []
        for claim in self.claims.find({ClaimStatus.RECEIVED, ClaimStatus.ANALYZING}):
            if claim.status is ClaimStatus.RECEIVED and now - claim.updated_at >= older_than:
                result.append(claim)
            elif (claim.status is ClaimStatus.ANALYZING and claim.analysis_started_at is not None
                  and now - claim.analysis_started_at >= self.lease):
                result.append(claim)
        return result

    # --- analista -----------------------------------------------------------------------------------------------------

    def review(
        self, claim_id: str, analyst: str, action: ReviewAction, refund_amount: float | None = None, note: str = "",
        customer_letter: str | None = None,
    ) -> Claim:
        claim = self.get(claim_id)
        if claim.status not in REVIEWABLE:
            raise AgentError(ErrorKind.CONFLICT, f"el reclamo {claim_id} está {claim.status.value}: no se puede revisar")
        decision = claim.decision
        suggested = decision.refund_amount if decision else 0.0
        amount = 0.0
        if action is ReviewAction.APPROVE:
            amount = suggested if refund_amount is None else refund_amount
            if amount <= 0 or amount > claim.fee_amount + 0.005:
                raise AgentError(ErrorKind.INVALID_REQUEST,
                                 f"el monto a devolver debe ser mayor que 0 y hasta S/ {claim.fee_amount:.2f}")
        review = Review(
            analyst=analyst, action=action, refund_amount=round(amount, 2), note=note,
            customer_letter=customer_letter if customer_letter is not None else (decision.customer_letter if decision else ""),
            reviewed_at=self.clock(),
            agreed_with_ai=(AGREES[action] == decision.recommendation) if decision else None,
            amount_edited=action is ReviewAction.APPROVE and decision is not None and abs(amount - suggested) > 0.005,
        )
        claim = self.claims.save(claim.model_copy(update={"status": REVIEW_STATUS[action], "review": review,
                                                          "updated_at": self.clock()}))
        agreed = "" if review.agreed_with_ai is None else (" · coincide con la recomendación" if review.agreed_with_ai
                                                          else " · distinta a la recomendación")
        self.event(claim_id, EventKind.REVIEW, f"{analyst} {REVIEW_VERB[action]}"
                    + (f" S/ {review.refund_amount:.2f}" if action is ReviewAction.APPROVE else "") + agreed,
                    review.model_dump(mode="json"))
        if action is ReviewAction.REJECT:
            self.event(claim_id, EventKind.LETTER, "Respuesta enviada al cliente", {"letter": review.customer_letter})
        return claim

    def retry(self, claim_id: str) -> Claim:
        """El analista devuelve a la cola un reclamo que agotó los intentos."""
        claim = self.get(claim_id)
        if claim.status is not ClaimStatus.FAILED:
            raise AgentError(ErrorKind.CONFLICT, f"el reclamo {claim_id} está {claim.status.value}: no se reintenta")
        claim = self.claims.save(claim.model_copy(update={"status": ClaimStatus.RECEIVED, "attempts": 0,
                                                          "updated_at": self.clock()}))
        self.event(claim_id, EventKind.QUEUED, "Reintento pedido por el analista")
        return claim

    def queued(self, claim_id: str, reason: str) -> None:
        """Deja constancia de que se encoló. Toca updated_at: el barrido no lo vuelve a encolar en la próxima pasada."""
        claim = self.claims.get(claim_id)
        if claim is not None and claim.status is ClaimStatus.RECEIVED:
            try:
                self.claims.save(claim.model_copy(update={"updated_at": self.clock()}))
            except AgentError as error:
                if error.kind is not ErrorKind.CONFLICT:  # otro proceso lo movió: ya no hace falta
                    raise
        self.event(claim_id, EventKind.QUEUED, reason)

    def get(self, claim_id: str) -> Claim:
        claim = self.claims.get(claim_id)
        if claim is None:
            raise AgentError(ErrorKind.NOT_FOUND, f"no existe el reclamo {claim_id}")
        return claim

    def event(self, claim_id: str, kind: EventKind, summary: str, data: dict | None = None) -> None:
        self.claims.add_events([CaseEvent(id=f"evt-{uuid4().hex[:12]}", claim_id=claim_id, at=self.clock(), kind=kind,
                                          summary=summary, data=data or {})])


class ClaimProcessor:
    """Lo que hace el agente con un expediente: analizarlo y, aprobado por el analista, ejecutar la devolución."""

    def __init__(self, workflow: ClaimWorkflow, analyzer: ClaimAnalyzer, refunds: RefundGateway) -> None:
        self.workflow = workflow
        self.analyzer = analyzer
        self.refunds = refunds

    def analyze(self, claim_id: str) -> Claim:
        claim = self.workflow.begin_analysis(claim_id)
        try:
            analysis = self.analyzer.assess(claim.id, claim.customer_id, claim.fee_id, claim.reason, claim.created_at.date())
        except Exception as error:
            detail = error.detail if isinstance(error, AgentError) else f"{type(error).__name__}: {error}"
            self.workflow.fail_analysis(claim_id, detail)
            raise
        return self.workflow.complete_analysis(claim, analysis)

    def assess(self, customer_id: str, fee_id: str, reason: str, claim_date: date) -> Analysis:
        """Sin expediente ni efectos: la evaluación offline y las pruebas."""
        return self.analyzer.assess("evaluacion", customer_id, fee_id, reason, claim_date)

    def resolve(self, claim_id: str) -> Claim:
        """Ejecuta la devolución aprobada. Se marca el expediente antes de devolver: una segunda llamada da CONFLICT."""
        workflow = self.workflow
        claim = workflow.get(claim_id)
        if claim.status is not ClaimStatus.APPROVED or claim.review is None:
            raise AgentError(ErrorKind.CONFLICT, f"el reclamo {claim_id} está {claim.status.value}: no hay devolución que ejecutar")
        fee = workflow.ledger.fee(claim.customer_id, claim.fee_id)
        if fee is None:
            raise AgentError(ErrorKind.NOT_FOUND, f"la comisión {claim.fee_id} ya no está en el ledger")
        if fee.status is FeeStatus.REFUNDED:
            raise AgentError(ErrorKind.CONFLICT, f"la comisión {fee.id} ya fue devuelta")
        resolution = self.refunds.refund(fee, claim.review.refund_amount, claim.reason)
        claim = workflow.claims.save(claim.model_copy(update={"status": ClaimStatus.REFUNDED, "resolution": resolution,
                                                              "updated_at": workflow.clock()}))
        workflow.event(claim_id, EventKind.REFUND,
                        f"Se abonaron S/ {resolution.amount:.2f} en la cuenta del cliente (operación {resolution.refund_id})",
                        resolution.model_dump(mode="json"))
        workflow.event(claim_id, EventKind.LETTER, "Respuesta enviada al cliente", {"letter": claim.review.customer_letter})
        return claim
