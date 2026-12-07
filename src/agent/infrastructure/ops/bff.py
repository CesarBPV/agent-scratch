"""El backend de los dos frontends locales: la app del cliente (/api/app) y el backoffice (/api/bo).

    uv run claims-bff      # http://127.0.0.1:8300 · sirve también web/dist si está construido

El navegador no tiene credenciales de Azure: este proceso usa tu az login para Cosmos, la cola, App Insights y el agente.
No llama al modelo: lo que necesita del agente (devolver, el asistente) se lo pide por HTTP.
"""

import logging
import random
from datetime import UTC, date, datetime
from typing import Annotated, Any
from uuid import UUID

import uvicorn
from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from agent.application.claim_kpis import compute_kpis
from agent.domain.claims import (
    Claim,
    ClaimStatus,
    EvalKind,
    EvalSchedule,
    EvalTrigger,
    EventKind,
    LedgerCustomer,
    LedgerFee,
    ReviewAction,
    business_days_between,
)
from agent.domain.errors import AgentError, ErrorKind
from agent.infrastructure.api.routes import ERROR_STATUS
from agent.infrastructure.config.settings import ROOT
from agent.infrastructure.ops.agent_client import AgentCallError
from agent.infrastructure.ops.services import OpsServices, build_services, load_labels
from agent.infrastructure.ops.telemetry_queries import AppInsightsQueries, TelemetryUnavailable

log = logging.getLogger("agent.ops.bff")

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=1000)]
CUSTOMER_STATUS = {
    ClaimStatus.RECEIVED: "Recibido",
    ClaimStatus.ANALYZING: "En evaluación",
    ClaimStatus.PENDING_REVIEW: "En evaluación",
    ClaimStatus.APPROVED: "Procede: devolución en curso",
    ClaimStatus.ESCALATED: "En revisión por un especialista",
    ClaimStatus.FAILED: "En evaluación",
    ClaimStatus.REFUNDED: "Resuelto: te devolvimos el monto",
    ClaimStatus.REJECTED: "Resuelto: no procede",
}
CUSTOMER_STEP = {
    ClaimStatus.RECEIVED: 0, ClaimStatus.ANALYZING: 1, ClaimStatus.PENDING_REVIEW: 1, ClaimStatus.FAILED: 1,
    ClaimStatus.ESCALATED: 1, ClaimStatus.APPROVED: 2, ClaimStatus.REFUNDED: 3, ClaimStatus.REJECTED: 3,
}


class ClaimRequest(BaseModel):
    customer_id: str
    fee_id: str
    reason: Reason
    channel: str = "app"


class ReviewRequest(BaseModel):
    analyst: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=60)]
    action: ReviewAction
    refund_amount: float | None = Field(default=None, ge=0)
    note: str = Field(default="", max_length=1000)
    customer_letter: str | None = Field(default=None, max_length=4000)


class EvalRequest(BaseModel):
    kind: EvalKind
    requested_by: str = "analista"


class ChatRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    session_id: UUID | None = None
    claim_id: str | None = None


class KnowledgeSearchRequest(BaseModel):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=500)]
    as_of: date | None = None
    top_k: int = Field(5, ge=1, le=20)


class BurstRequest(BaseModel):
    count: int = Field(10, ge=1, le=35)


def create_bff(services: OpsServices | None = None, telemetry: AppInsightsQueries | None = None) -> FastAPI:
    services = services or build_services()
    if telemetry is None and services.ops.appinsights_resource_id:
        telemetry = AppInsightsQueries(services.ops.appinsights_resource_id)
    app = FastAPI(title="Banco Demo · reclamos (local)")
    app.include_router(_customer_router(services), prefix="/api/app")
    app.include_router(_backoffice_router(services, telemetry), prefix="/api/bo")

    @app.exception_handler(AgentError)
    async def agent_error(request: Request, error: AgentError) -> JSONResponse:
        return JSONResponse(status_code=ERROR_STATUS.get(error.kind, 500), content={"error": error.kind, "detail": error.detail})

    @app.exception_handler(AgentCallError)
    async def agent_call_error(request: Request, error: AgentCallError) -> JSONResponse:
        status = error.status if 400 <= error.status < 600 else 502
        return JSONResponse(status_code=status, content={"error": error.kind, "detail": f"agente: {error.detail}"})

    _serve_web(app, services)
    return app


# --- app del cliente ----------------------------------------------------------------------------------------------------


def _customer_router(services: OpsServices) -> APIRouter:
    router = APIRouter()
    ledger, claims = services.backend.ledger, services.backend.claims

    @router.get("/customers")
    def customers() -> list[dict[str, Any]]:
        """Clientes demo para el inicio de sesión simulado (sin contraseñas: es una demo)."""
        return [_customer_card(customer) for customer in ledger.customers()]

    @router.get("/customers/{customer_id}")
    def customer(customer_id: str) -> dict[str, Any]:
        return _customer_card(_customer_or_404(services, customer_id))

    @router.get("/customers/{customer_id}/fees")
    def fees(customer_id: str) -> list[dict[str, Any]]:
        _customer_or_404(services, customer_id)
        open_by_fee = {claim.fee_id: claim for claim in reversed(claims.find(customer_id=customer_id))}
        return [{**fee.model_dump(mode="json"), "claim": _claim_brief(open_by_fee.get(fee.id))} for fee in ledger.fees(customer_id)]

    @router.get("/customers/{customer_id}/movements")
    def movements(customer_id: str) -> list[dict[str, Any]]:
        _customer_or_404(services, customer_id)
        items = [{"id": t.id, "date": t.date.isoformat(), "description": t.description, "amount": t.amount, "kind": "operation"}
                 for t in ledger.transactions(customer_id)]
        items += [{"id": fee.id, "date": fee.date.isoformat(), "description": f"COMISIÓN · {fee.description.upper()}",
                   "amount": -fee.amount, "kind": "fee"} for fee in ledger.fees(customer_id)]
        return sorted(items, key=lambda item: (item["date"], item["id"]), reverse=True)

    @router.get("/customers/{customer_id}/claims")
    def customer_claims(customer_id: str) -> list[dict[str, Any]]:
        return [_customer_view(claim) for claim in claims.find(customer_id=customer_id, limit=100)]

    @router.post("/claims", status_code=201)
    def submit(request: ClaimRequest) -> dict[str, Any]:
        claim = services.workflow.submit(request.customer_id, request.fee_id, request.reason, request.channel)
        _enqueue(services, claim.id, "Encolado para el agente")
        return _customer_view(claim)

    @router.get("/claims/{claim_id}")
    def claim_detail(claim_id: str, customer_id: str) -> dict[str, Any]:
        claim = claims.get(claim_id)
        if claim is None or claim.customer_id != customer_id:  # un cliente solo ve sus reclamos
            raise HTTPException(404, "no existe el reclamo")
        return _customer_view(claim)

    return router


def _customer_card(customer: LedgerCustomer) -> dict[str, Any]:
    balances = sorted(customer.monthly_avg_balance.items())
    seed = sum(ord(char) for char in customer.id)
    balance = balances[-1][1] if balances else round(800 + (seed * 137) % 4200 + (seed % 100) / 100, 2)
    return {
        "id": customer.id, "full_name": customer.full_name, "first_name": customer.full_name.split()[0],
        "segment": customer.segment, "account_product": customer.account_product.value,
        "account_masked": customer.account_masked, "card_product": customer.card_product.value if customer.card_product else None,
        "card_masked": customer.card_masked, "available_balance": balance,
    }


def _claim_brief(claim: Claim | None) -> dict[str, Any] | None:
    if claim is None:
        return None
    return {"id": claim.id, "status": claim.status.value, "status_label": CUSTOMER_STATUS[claim.status]}


def _customer_view(claim: Claim) -> dict[str, Any]:
    """Lo que ve el cliente: el estado en sus palabras y la respuesta solo cuando el analista ya decidió."""
    final = claim.status in (ClaimStatus.REFUNDED, ClaimStatus.REJECTED)
    letter = claim.review.customer_letter if final and claim.review else None
    return {
        "id": claim.id, "fee_id": claim.fee_id, "fee_description": claim.fee_description, "fee_amount": claim.fee_amount,
        "fee_date": claim.fee_date.isoformat() if claim.fee_date else None, "reason": claim.reason, "channel": claim.channel,
        "status": claim.status.value, "status_label": CUSTOMER_STATUS[claim.status], "step": CUSTOMER_STEP[claim.status],
        "created_at": claim.created_at.isoformat(), "due_on": claim.due_on.isoformat(), "final": final, "letter": letter,
        "refund_amount": claim.resolution.amount if claim.resolution else None,
        "resolved_at": (claim.resolution.executed_at if claim.resolution else claim.review.reviewed_at if final and claim.review
                        else None),
    }


# --- backoffice ---------------------------------------------------------------------------------------------------------


def _backoffice_router(services: OpsServices, telemetry: AppInsightsQueries | None) -> APIRouter:
    router = APIRouter()
    backend, workflow = services.backend, services.workflow

    @router.get("/claims")
    def inbox(status: Annotated[list[ClaimStatus] | None, Query()] = None, limit: int = 200) -> list[dict[str, Any]]:
        today = date.today()
        return [_inbox_row(claim, today) for claim in backend.claims.find(set(status) if status else None, limit=limit)]

    @router.get("/claims/{claim_id}")
    def case(claim_id: str) -> dict[str, Any]:
        claim = workflow.get(claim_id)
        customer = backend.ledger.customer(claim.customer_id)
        fees = backend.ledger.fees(claim.customer_id)
        fee = next((item for item in fees if item.id == claim.fee_id), None)
        return {
            "claim": claim.model_dump(mode="json"),
            "customer": _customer_card(customer) | {
                "paper_statement_opt_in": customer.paper_statement_opt_in, "monthly_avg_balance": customer.monthly_avg_balance,
                "document_masked": customer.document_masked,
            } if customer else None,
            "fee": fee.model_dump(mode="json") if fee else None,
            "related_fees": [_fee_row(item) for item in fees if fee is None or (item.id != fee.id and abs((item.date - fee.date).days) <= 45)],
            "events": [event.model_dump(mode="json") for event in backend.claims.events(claim_id)],
            "sla_business_days": _sla(claim, date.today()),
        }

    @router.post("/claims/{claim_id}/review")
    def review(claim_id: str, request: ReviewRequest) -> dict[str, Any]:
        claim = workflow.review(claim_id, request.analyst, request.action, request.refund_amount, request.note,
                                request.customer_letter)
        if request.action is not ReviewAction.APPROVE:
            return {"claim": claim.model_dump(mode="json"), "resolve_error": None}
        return _resolve(services, claim)

    @router.post("/claims/{claim_id}/resolve")
    def resolve(claim_id: str) -> dict[str, Any]:
        return _resolve(services, workflow.get(claim_id))

    @router.post("/claims/{claim_id}/retry")
    def retry(claim_id: str) -> dict[str, Any]:
        claim = workflow.retry(claim_id)
        _enqueue(services, claim.id, "Reencolado por el analista")
        return {"claim": claim.model_dump(mode="json")}

    @router.get("/analyses")
    def analyses(limit: int = 100) -> list[dict[str, Any]]:
        """Los últimos análisis del agente, para la vista técnica: consumo, latencia, versión y la traza."""
        rows = []
        for claim in backend.claims.find(limit=500):
            decision = claim.decision
            if decision is None:
                continue
            rows.append({
                "claim_id": claim.id, "analyzed_at": decision.analyzed_at.isoformat() if decision.analyzed_at else None,
                "recommendation": decision.recommendation.value, "rules": decision.rules_recommendation.value,
                "llm": decision.llm_recommendation.value if decision.llm_recommendation else None,
                "agreement": decision.agreement, "confidence": decision.confidence, "duration_ms": decision.duration_ms,
                "llm_ms": decision.usage.latency_ms, "prompt_tokens": decision.usage.prompt_tokens,
                "completion_tokens": decision.usage.completion_tokens, "models": decision.usage.models,
                "blocked": decision.blocked.value if decision.blocked else None, "agent_version": decision.agent_version,
                "trace_id": decision.trace_id, "attempts": claim.attempts, "status": claim.status.value,
            })
        rows.sort(key=lambda row: row["analyzed_at"] or "", reverse=True)
        return rows[:limit]

    @router.get("/claims/{claim_id}/trace")
    def trace(claim_id: str) -> dict[str, Any]:
        claim = workflow.get(claim_id)
        events = [event.model_dump(mode="json") for event in backend.claims.events(claim_id)]
        trace_id = claim.decision.trace_id if claim.decision else ""
        result: dict[str, Any] = {"trace_id": trace_id, "events": events, "spans": [], "telemetry_error": None}
        if not trace_id:
            result["telemetry_error"] = "El análisis no tiene trace id (el agente corrió sin telemetría)."
        elif telemetry is None:
            result["telemetry_error"] = "Falta OPS_APPINSIGHTS_RESOURCE_ID en el .env."
        else:
            try:
                result["spans"] = telemetry.trace(trace_id)
                if not result["spans"]:
                    result["telemetry_error"] = "App Insights todavía no tiene la traza: tarda de 1 a 5 minutos."
            except (TelemetryUnavailable, ValueError) as error:
                result["telemetry_error"] = str(error)
        return result

    @router.get("/kpis")
    def kpis() -> dict[str, Any]:
        ops = services.ops
        result = compute_kpis(backend.claims.find(limit=2000), datetime.now(UTC), ops.price_input_per_million,
                              ops.price_output_per_million)
        result["queue"] = {"claims": _depth(services.claims_queue), "evals": _depth(services.eval_queue)}
        return result

    @router.get("/telemetry")
    def app_insights(days: int = Query(14, ge=1, le=90)) -> dict[str, Any]:
        if telemetry is None:
            return {"available": False, "error": "Falta OPS_APPINSIGHTS_RESOURCE_ID en el .env."}
        try:
            return {"available": True, **telemetry.overview(days)}
        except TelemetryUnavailable as error:
            return {"available": False, "error": str(error)}

    @router.get("/evals")
    def eval_runs(limit: int = 30) -> list[dict[str, Any]]:
        return [run.model_dump(mode="json") for run in backend.evals.runs(limit)]

    @router.post("/evals", status_code=202)
    def start_eval(request: EvalRequest) -> dict[str, Any]:
        run = services.evaluator.create(request.kind, EvalTrigger.MANUAL, request.requested_by)
        services.eval_queue.send({"run_id": run.id})
        return run.model_dump(mode="json")

    @router.get("/evals/schedule")
    def get_schedule() -> dict[str, Any]:
        return backend.evals.schedule().model_dump(mode="json")

    @router.put("/evals/schedule")
    def put_schedule(schedule: EvalSchedule) -> dict[str, Any]:
        current = backend.evals.schedule()
        merged = schedule.model_copy(update={"last_offline": current.last_offline, "last_online": current.last_online,
                                             "etag": current.etag})
        for value in (merged.offline_time, merged.online_time):
            hour, _, minute = value.partition(":")
            if not (hour.isdigit() and minute.isdigit() and int(hour) < 24 and int(minute) < 60):
                raise HTTPException(422, f"hora inválida: {value} (HH:MM)")
        return backend.evals.save_schedule(merged).model_dump(mode="json")

    @router.get("/evals/{run_id}")
    def eval_run(run_id: str) -> dict[str, Any]:
        run = backend.evals.get_run(run_id)
        if run is None:
            raise HTTPException(404, "no existe la corrida")
        return {"run": run.model_dump(mode="json"), "results": [r.model_dump(mode="json") for r in backend.evals.results(run_id)]}

    @router.post("/chat")
    def chat(request: ChatRequest) -> dict[str, Any]:
        return services.agent.analyst_chat(request.message, str(request.session_id) if request.session_id else None,
                                           request.claim_id)

    @router.get("/knowledge/documents")
    def knowledge_documents() -> list[dict[str, Any]]:
        corpus = ROOT / "data" / "corpus" / services.settings.domain
        return [document | {"has_file": (corpus / document["source"]).is_file()}
                for document in services.agent.knowledge_documents()]

    @router.get("/knowledge/documents/{source}")
    def knowledge_document(source: str) -> list[dict[str, Any]]:
        return services.agent.knowledge_document(source)

    @router.post("/knowledge/search")
    def knowledge_search(request: KnowledgeSearchRequest) -> list[dict[str, Any]]:
        return services.agent.knowledge_search(request.query, request.as_of.isoformat() if request.as_of else None,
                                               request.top_k)

    @router.get("/knowledge/files/{source}")
    def knowledge_file(source: str) -> FileResponse:
        """El documento original, tal como se ingirió (solo si el repo lo tiene: corre local)."""
        corpus = (ROOT / "data" / "corpus" / services.settings.domain).resolve()
        path = (corpus / source).resolve()
        if path.parent != corpus or not path.is_file():
            raise HTTPException(404, "no está el archivo original en data/corpus")
        return FileResponse(path, filename=path.name, content_disposition_type="inline")

    @router.get("/agent")
    def agent_status() -> dict[str, Any]:
        try:
            return {"reachable": True, "url": services.ops.agent_url, **services.agent.version()}
        except AgentCallError as error:
            return {"reachable": False, "url": services.ops.agent_url, "error": error.detail}

    @router.post("/demo/burst", status_code=201)
    def burst(request: BurstRequest) -> dict[str, Any]:
        """Demo: N reclamos de golpe con los casos etiquetados (como una noche de reclamos). Salta las comisiones con un
        reclamo abierto o ya devueltas."""
        labels = load_labels(services.settings.domain)
        random.Random().shuffle(labels)
        created, skipped = [], 0
        for case in labels:
            if len(created) >= request.count:
                break
            try:
                claim = workflow.submit(case.customer_id, case.fee_id, case.reason, random.choice(["app", "app", "whatsapp"]))
            except AgentError as error:
                if error.kind in (ErrorKind.CONFLICT, ErrorKind.INVALID_REQUEST):
                    skipped += 1
                    continue
                raise
            _enqueue(services, claim.id, "Encolado para el agente (demo)")
            created.append(claim.id)
        return {"created": created, "skipped": skipped}

    return router


def _inbox_row(claim: Claim, today: date) -> dict[str, Any]:
    decision = claim.decision
    return {
        "id": claim.id, "customer_id": claim.customer_id, "customer_name": claim.customer_name, "fee_id": claim.fee_id,
        "fee_description": claim.fee_description, "fee_amount": claim.fee_amount, "channel": claim.channel,
        "status": claim.status.value, "created_at": claim.created_at.isoformat(), "due_on": claim.due_on.isoformat(),
        "sla_business_days": _sla(claim, today), "attempts": claim.attempts, "last_error": claim.last_error,
        "recommendation": decision.recommendation.value if decision else None,
        "refund_amount": decision.refund_amount if decision else None,
        "confidence": decision.confidence if decision else None, "agreement": decision.agreement if decision else None,
        "blocked": decision.blocked.value if decision and decision.blocked else None,
        "findings": [finding.kind.value for finding in decision.findings] if decision else [],
        "review_action": claim.review.action.value if claim.review else None,
        "agreed_with_ai": claim.review.agreed_with_ai if claim.review else None,
    }


def _fee_row(fee: LedgerFee) -> dict[str, Any]:
    return {"id": fee.id, "date": fee.date.isoformat(), "description": fee.description, "amount": fee.amount,
            "status": fee.status.value, "operation_id": fee.operation_id}


def _sla(claim: Claim, today: date) -> int | None:
    if claim.status in (ClaimStatus.REFUNDED, ClaimStatus.REJECTED):
        return None
    return business_days_between(today, claim.due_on)


def _resolve(services: OpsServices, claim: Claim) -> dict[str, Any]:
    """Aprobado por el analista: el agente ejecuta la devolución. Si falla, el reclamo queda aprobado y se reintenta."""
    try:
        resolved = services.agent.resolve(claim.id)
        return {"claim": resolved, "resolve_error": None}
    except AgentCallError as error:
        log.warning("%s: la devolución falló: %s", claim.id, error)
        fresh = services.workflow.get(claim.id)
        return {"claim": fresh.model_dump(mode="json"), "resolve_error": error.detail}


def _enqueue(services: OpsServices, claim_id: str, reason: str) -> None:
    """Si la cola no responde, el reclamo igual quedó en Cosmos: el barrido del worker lo encolará."""
    try:
        services.claims_queue.send({"claim_id": claim_id})
        services.workflow.queued(claim_id, reason)
    except AgentError as error:
        log.warning("%s no se pudo encolar (%s): lo retomará el barrido", claim_id, error.detail)
        services.workflow.event(claim_id, EventKind.QUEUED, "No se pudo encolar: lo retomará el barrido",
                                {"error": error.detail})


def _depth(queue) -> int | None:
    try:
        return queue.depth()
    except Exception:
        return None


def _customer_or_404(services: OpsServices, customer_id: str) -> LedgerCustomer:
    customer = services.backend.ledger.customer(customer_id)
    if customer is None:
        raise HTTPException(404, "no existe el cliente")
    return customer


def _serve_web(app: FastAPI, services: OpsServices) -> None:
    """Sirve el frontend construido (npm run build). Cualquier ruta que no sea /api devuelve index.html (SPA)."""
    dist = services.ops.web_dist
    if not (dist / "index.html").is_file():
        log.info("Sin %s: corre el frontend con npm run dev (proxy a este puerto) o constrúyelo con npm run build", dist)
        return
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):  # una ruta de API que no existe no es una pantalla
            raise HTTPException(404, "no existe")
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and dist.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(dist / "index.html")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("azure").setLevel(logging.WARNING)
    services = build_services()
    uvicorn.run(create_bff(services), host=services.ops.bff_host, port=services.ops.bff_port)


if __name__ == "__main__":
    main()
