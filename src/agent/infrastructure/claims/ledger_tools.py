"""Las tools del asistente del analista: solo lectura, por construcción. No existe una tool que cambie algo."""

import json
from typing import Any

from agent.domain.claims import ClaimStatus
from agent.domain.models import ToolCall, ToolDefinition, ToolResult, ToolStatus
from agent.domain.ports import ClaimRepository, FeeLedger

CLAIM_ID = {"type": "string", "description": "Código del reclamo, por ejemplo CLM-261206-1A2B3.", "pattern": "^CLM-"}
CUSTOMER_ID = {"type": "string", "description": "Código del cliente, por ejemplo CUS-2001.", "pattern": "^CUS-\\d{4}$"}

DEFINITIONS = [
    ToolDefinition(
        name="get_claim",
        description="Un reclamo: el motivo del cliente, la comisión, la recomendación del agente con sus hallazgos y la "
        "revisión del analista, si la hay.",
        parameters={"type": "object", "properties": {"claim_id": CLAIM_ID}, "required": ["claim_id"],
                    "additionalProperties": False},
        sensitive=False,
    ),
    ToolDefinition(
        name="get_customer_fees",
        description="El perfil del cliente que importa para el tarifario (producto, tarjeta, exoneraciones) y sus "
        "comisiones cobradas, con su estado.",
        parameters={"type": "object", "properties": {"customer_id": CUSTOMER_ID}, "required": ["customer_id"],
                    "additionalProperties": False},
        sensitive=False,
    ),
    ToolDefinition(
        name="search_claims",
        description="Los reclamos más recientes, opcionalmente filtrados por estado: received, analyzing, pending_review, "
        "approved, refunded, rejected, escalated, failed.",
        parameters={"type": "object", "properties": {
            "status": {"type": "string", "enum": [status.value for status in ClaimStatus]},
            "customer_id": CUSTOMER_ID,
        }, "additionalProperties": False},
        sensitive=False,
    ),
]


class LedgerTools:
    """Implementa Tools sobre Cosmos (ledger y expedientes). Solo consultas: el asistente del analista no actúa."""

    def __init__(self, ledger: FeeLedger, claims: ClaimRepository) -> None:
        self.ledger = ledger
        self.claims = claims

    def definitions(self) -> list[ToolDefinition]:
        return DEFINITIONS

    def call(self, call: ToolCall) -> ToolResult:
        match call.name:
            case "get_claim":
                content = self._claim(call.arguments["claim_id"])
            case "get_customer_fees":
                content = self._customer(call.arguments["customer_id"])
            case "search_claims":
                content = self._search(call.arguments.get("status"), call.arguments.get("customer_id"))
            case _:
                return ToolResult(call=call, status=ToolStatus.ERROR, content=_json({"error": f"La tool {call.name} no existe."}))
        if "error" in content:
            return ToolResult(call=call, status=ToolStatus.ERROR, content=_json(content))
        return ToolResult(call=call, status=ToolStatus.OK, content=_json(content))

    def _claim(self, claim_id: str) -> dict[str, Any]:
        claim = self.claims.get(claim_id)
        if claim is None:
            return {"error": f"No existe el reclamo {claim_id}."}
        decision = claim.decision
        return {
            "id": claim.id, "status": claim.status.value, "customer_id": claim.customer_id, "fee_id": claim.fee_id,
            "fee": f"{claim.fee_description} del {claim.fee_date} por S/ {claim.fee_amount:.2f}",
            "reason": claim.reason, "created_at": claim.created_at.isoformat(), "due_on": claim.due_on.isoformat(),
            "recommendation": None if decision is None else {
                "recommendation": decision.recommendation.value, "refund_amount": decision.refund_amount,
                "confidence": decision.confidence, "rules": decision.rules_recommendation.value,
                "model": decision.llm_recommendation.value if decision.llm_recommendation else None,
                "findings": [f"{finding.kind.value}: {finding.detail}" for finding in decision.findings],
                "reasoning": decision.reasoning,
            },
            "review": None if claim.review is None else {
                "action": claim.review.action.value, "refund_amount": claim.review.refund_amount, "note": claim.review.note,
                "analyst": claim.review.analyst,
            },
        }

    def _customer(self, customer_id: str) -> dict[str, Any]:
        customer = self.ledger.customer(customer_id)
        if customer is None:
            return {"error": f"No existe el cliente {customer_id} en el ledger."}
        return {
            "customer": {"id": customer.id, "account_product": customer.account_product.value,
                         "card_product": customer.card_product.value if customer.card_product else None,
                         "segment": customer.segment, "paper_statement_opt_in": customer.paper_statement_opt_in,
                         "monthly_avg_balance": customer.monthly_avg_balance},
            "fees": [{"id": fee.id, "date": fee.date.isoformat(), "description": fee.description, "amount": fee.amount,
                      "status": fee.status.value} for fee in self.ledger.fees(customer_id)],
        }

    def _search(self, status: str | None, customer_id: str | None) -> dict[str, Any]:
        claims = self.claims.find({ClaimStatus(status)} if status else None, customer_id=customer_id, limit=20)
        return {"claims": [{
            "id": claim.id, "status": claim.status.value, "customer_id": claim.customer_id,
            "fee": f"{claim.fee_description} S/ {claim.fee_amount:.2f}", "created_at": claim.created_at.isoformat(),
            "recommendation": claim.decision.recommendation.value if claim.decision else None,
        } for claim in claims]}


def _json(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)
