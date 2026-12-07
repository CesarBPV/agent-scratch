from datetime import UTC, datetime, timedelta

import pytest
from claims_fakes import LABELS_FILE, Clock, backend
from fakes import FakeJudge
from fastapi.testclient import TestClient

from agent.application.claim_evaluation import ClaimEvaluator
from agent.application.claim_kpis import compute_kpis
from agent.application.claim_service import ClaimWorkflow
from agent.domain.claims import (
    ClaimDecision,
    ClaimStatus,
    EvalKind,
    EvalStatus,
    EvalTrigger,
    Finding,
    FindingKind,
    LabeledClaim,
    Recommendation,
    ReviewAction,
)
from agent.domain.models import Usage
from agent.infrastructure.config.settings import OpsSettings, Settings
from agent.infrastructure.ops.agent_client import AgentCallError
from agent.infrastructure.ops.bff import create_bff
from agent.infrastructure.ops.queue import InMemoryWorkQueue
from agent.infrastructure.ops.services import OpsServices
from agent.infrastructure.ops.worker import ClaimsConsumer, EvalScheduler, Sweeper

LABELS = [LabeledClaim.model_validate_json(line) for line in LABELS_FILE.read_text(encoding="utf-8").splitlines()]


def decision(recommendation=Recommendation.APPROVE, amount=7.5, findings=(FindingKind.DUPLICATE,)) -> ClaimDecision:
    return ClaimDecision(
        recommendation=recommendation, refund_amount=amount, confidence=0.9,
        findings=[Finding(kind=kind, detail="x", refundable_amount=amount) for kind in findings],
        reasoning="r", customer_letter="carta", rules_recommendation=recommendation, llm_recommendation=recommendation,
        agreement=True, usage=Usage(prompt_tokens=100, completion_tokens=20, latency_ms=900), duration_ms=1200,
        analyzed_at=datetime.now(UTC),
    )


class FakeAgent:
    """El agente visto desde el worker y el backoffice: analiza escribiendo en el mismo backend en memoria."""

    def __init__(self, data, workflow: ClaimWorkflow, fail_times: int = 0, status: int = 502) -> None:
        self.data, self.workflow = data, workflow
        self.fail_times, self.status = fail_times, status
        self.analyzed: list[str] = []

    def analyze(self, claim_id: str) -> dict:
        if self.fail_times:
            self.fail_times -= 1
            raise AgentCallError(self.status, "upstream", "falla simulada")
        claim = self.workflow.begin_analysis(claim_id)
        from agent.domain.claims import Analysis
        done = self.workflow.complete_analysis(claim, Analysis(decision=decision(), events=[]))
        self.analyzed.append(claim_id)
        return done.model_dump(mode="json")

    def resolve(self, claim_id: str) -> dict:
        from agent.application.claim_service import ClaimProcessor
        from agent.infrastructure.claims.refunds import LedgerRefundGateway
        return ClaimProcessor(self.workflow, None, LedgerRefundGateway(self.data.ledger)).resolve(claim_id).model_dump(mode="json")

    def assess(self, customer_id, fee_id, reason, claim_date) -> ClaimDecision:
        return decision()

    def analyst_chat(self, message, session_id=None, claim_id=None) -> dict:
        return {"answer": f"[fake] {message}", "claim_id": claim_id}

    def version(self) -> dict:
        return {"version": "test", "claims_model": "fake"}

    def knowledge_documents(self) -> list:
        return [{"source": "fee-refund-policy.docx", "chunks": 3}, {"source": "no-existe.pdf", "chunks": 1}]

    def knowledge_search(self, query, as_of=None, top_k=5) -> list:
        return [{"source": "fee-refund-policy.docx", "query": query, "as_of": as_of}]


def services(fail_times: int = 0, status: int = 502):
    data = backend()
    workflow = ClaimWorkflow(data.claims, data.ledger)
    agent = FakeAgent(data, workflow, fail_times, status)
    evaluator = ClaimEvaluator(data.evals, data.claims, LABELS[:4], lambda case: agent.assess(None, None, None, None),
                               judge=FakeJudge(), agent_info=lambda: {"version": "test"})
    return OpsServices(
        settings=Settings(_env_file=None, domain="fees"), ops=OpsSettings(_env_file=None), backend=data, workflow=workflow,
        claims_queue=InMemoryWorkQueue(), eval_queue=InMemoryWorkQueue(), agent=agent, evaluator=evaluator,
    )


def consumer(ops: OpsServices) -> ClaimsConsumer:
    return ClaimsConsumer(ops.claims_queue, ops.agent, concurrency=2, visibility_timeout_s=60, max_dequeue=3)


def test_consumer_analyzes_and_deletes_the_message():
    ops = services()
    claim = ops.workflow.submit("CUS-2001", "FEE-7002", "Me cobraron dos veces.")
    ops.claims_queue.send({"claim_id": claim.id})
    assert consumer(ops).poll() == 1
    assert ops.claims_queue.depth() == 0
    assert ops.workflow.get(claim.id).status is ClaimStatus.PENDING_REVIEW


def test_a_failed_analysis_keeps_the_message_until_it_is_poisoned():
    ops = services(fail_times=5)
    claim = ops.workflow.submit("CUS-2001", "FEE-7002", "Me cobraron dos veces.")
    ops.claims_queue.send({"claim_id": claim.id})
    worker = consumer(ops)
    outcomes = []
    for _ in range(3):
        outcomes.append(worker.process(ops.claims_queue.receive(1, 60)[0]))
        ops.claims_queue.release_all()
    assert outcomes == ["retry", "retry", "poisoned"]
    assert ops.claims_queue.depth() == 0


def test_a_claim_that_was_already_analyzed_is_skipped():
    ops = services(fail_times=1, status=409)
    ops.claims_queue.send({"claim_id": "CLM-X"})
    assert consumer(ops).process(ops.claims_queue.receive(1, 60)[0]) == "skipped"
    assert ops.claims_queue.depth() == 0


def test_sweeper_requeues_a_claim_that_never_reached_the_queue_once():
    ops = services()
    clock = Clock(datetime.now(UTC))
    ops.workflow.clock = clock
    claim = ops.workflow.submit("CUS-2001", "FEE-7002", "Me cobraron dos veces.")  # nunca se encoló
    sweeper = Sweeper(ops.workflow, ops.claims_queue, timedelta(minutes=10))
    assert sweeper.sweep() == 0
    clock.advance(minutes=11)
    assert sweeper.sweep() == 1
    assert sweeper.sweep() == 0  # ya se reencoló: no se duplica en la próxima pasada
    assert ops.claims_queue.depth() == 1


def test_scheduler_fires_once_a_day_after_the_hour():
    ops = services()
    now = {"value": datetime(2026, 12, 6, 1, 59)}
    scheduler = EvalScheduler(ops.backend.evals, ops.evaluator, ops.eval_queue, clock=lambda: now["value"])
    assert scheduler.tick() == []
    now["value"] = datetime(2026, 12, 6, 2, 0)
    assert len(scheduler.tick()) == 1  # offline a las 02:00
    assert scheduler.tick() == []
    now["value"] = datetime(2026, 12, 6, 2, 31)
    assert len(scheduler.tick()) == 1  # online a las 02:30
    now["value"] = datetime(2026, 12, 7, 3, 0)
    assert len(scheduler.tick()) == 2
    assert ops.eval_queue.depth() == 4
    assert all(run.trigger is EvalTrigger.SCHEDULED for run in ops.backend.evals.runs())


def test_offline_run_scores_against_the_labels_and_finds_regressions():
    ops = services()
    first = ops.evaluator.run(ops.evaluator.create(EvalKind.OFFLINE, EvalTrigger.MANUAL).id)
    assert first.status is EvalStatus.DONE and first.total == 4
    # el fake siempre aprueba S/ 7.50 por duplicado: acierta solo claims-03
    assert first.metrics["recommendation_accuracy"] == 0.75
    assert {result.case_id for result in ops.backend.evals.results(first.id) if result.passed} == {"claims-03"}

    ops.evaluator.assess = lambda case: decision(Recommendation.REJECT, 0.0, (FindingKind.CORRECT_CHARGE,))
    second = ops.evaluator.run(ops.evaluator.create(EvalKind.OFFLINE, EvalTrigger.MANUAL).id)
    assert second.regressions == ["claims-03"]


def test_a_case_that_errors_does_not_sink_the_run():
    ops = services()

    def flaky(case):
        if case.id == "claims-02":
            raise AgentCallError(502, "upstream", "falla")
        return decision()

    ops.evaluator.assess = flaky
    run = ops.evaluator.run(ops.evaluator.create(EvalKind.OFFLINE, EvalTrigger.MANUAL).id)
    assert run.status is EvalStatus.DONE and run.metrics["errors"] == 1


def test_online_run_measures_agreement_with_the_analyst():
    ops = services()
    for fee_id, action in [("FEE-7002", ReviewAction.APPROVE), ("FEE-7003", ReviewAction.REJECT)]:
        claim = ops.workflow.submit("CUS-2001", fee_id, "Me cobraron dos veces.")
        ops.agent.analyze(claim.id)
        ops.workflow.review(claim.id, "ana", action)
    run = ops.evaluator.run(ops.evaluator.create(EvalKind.ONLINE, EvalTrigger.MANUAL).id)
    assert run.metrics["cases"] == 2
    assert run.metrics["analyst_agreement"] == 0.5
    assert run.metrics["judged"] == 2 and run.metrics["groundedness"] == 4


def test_kpis_cover_operations_quality_and_efficiency():
    ops = services()
    claim = ops.workflow.submit("CUS-2001", "FEE-7002", "Me cobraron dos veces.")
    ops.agent.analyze(claim.id)
    ops.workflow.review(claim.id, "ana", ReviewAction.APPROVE)
    ops.agent.resolve(claim.id)
    ops.workflow.submit("CUS-2001", "FEE-7003", "Otro reclamo.")
    kpis = compute_kpis(ops.backend.claims.find(), datetime.now(UTC), 1.0, 2.0)
    assert kpis["operations"]["total"] == 2 and kpis["operations"]["refunded_amount"] == 7.5
    assert kpis["quality"]["analyst_agreement"] == 1.0
    assert kpis["efficiency"]["tokens_per_case"] == 120
    assert kpis["efficiency"]["cost_total"] == pytest.approx((100 * 1 + 20 * 2) / 1e6, abs=1e-4)
    assert sum(day["received"] for day in kpis["daily"]) == 2


def test_bff_customer_flow_from_fees_to_letter():
    ops = services()
    api = TestClient(create_bff(ops))
    assert any(customer["id"] == "CUS-2001" for customer in api.get("/api/app/customers").json())
    fees = api.get("/api/app/customers/CUS-2001/fees").json()
    assert {fee["id"] for fee in fees} >= {"FEE-7002"} and all(fee["claim"] is None for fee in fees)

    created = api.post("/api/app/claims", json={"customer_id": "CUS-2001", "fee_id": "FEE-7002",
                                                "reason": "Me cobraron dos veces el retiro."})
    assert created.status_code == 201 and created.json()["status_label"] == "Recibido"
    claim_id = created.json()["id"]
    assert ops.claims_queue.depth() == 1
    assert api.post("/api/app/claims", json={"customer_id": "CUS-2001", "fee_id": "FEE-7002",
                                             "reason": "Otra vez lo mismo."}).status_code == 409

    consumer(ops).poll()
    inbox = api.get("/api/bo/claims", params={"status": "pending_review"}).json()
    assert [row["id"] for row in inbox] == [claim_id] and inbox[0]["recommendation"] == "approve"

    reviewed = api.post(f"/api/bo/claims/{claim_id}/review", json={"analyst": "ana", "action": "approve"}).json()
    assert reviewed["resolve_error"] is None and reviewed["claim"]["status"] == "refunded"
    view = api.get(f"/api/app/claims/{claim_id}", params={"customer_id": "CUS-2001"}).json()
    assert view["final"] and view["letter"] == "carta" and view["refund_amount"] == 7.5
    assert api.get(f"/api/app/claims/{claim_id}", params={"customer_id": "CUS-2002"}).status_code == 404


def test_bff_backoffice_case_kpis_evals_and_chat():
    ops = services()
    api = TestClient(create_bff(ops))
    claim = ops.workflow.submit("CUS-2001", "FEE-7002", "Me cobraron dos veces.")
    ops.agent.analyze(claim.id)
    case = api.get(f"/api/bo/claims/{claim.id}").json()
    assert case["fee"]["id"] == "FEE-7002" and case["customer"]["account_product"] == "Cuenta Simple"
    assert case["events"][0]["kind"] == "submitted"
    assert api.get("/api/bo/kpis").json()["queue"]["claims"] == 0
    assert api.get("/api/bo/telemetry").json()["available"] is False
    assert len(api.get("/api/bo/analyses").json()) == 1

    run = api.post("/api/bo/evals", json={"kind": "offline"}).json()
    assert run["status"] == "queued" and ops.eval_queue.depth() == 1
    schedule = api.put("/api/bo/evals/schedule", json={"offline_time": "03:30", "offline_enabled": True,
                                                        "online_enabled": False, "online_time": "04:00"}).json()
    assert schedule["offline_time"] == "03:30" and not schedule["online_enabled"]
    assert api.put("/api/bo/evals/schedule", json={"offline_time": "25:00"}).status_code == 422

    answer = api.post("/api/bo/chat", json={"message": "¿Qué dice la política?", "claim_id": claim.id}).json()
    assert answer["claim_id"] == claim.id
    burst = api.post("/api/bo/demo/burst", json={"count": 5}).json()
    assert len(burst["created"]) == 5


def test_bff_knowledge_proxies_the_agent_and_serves_the_original_file():
    api = TestClient(create_app_for(services()))
    documents = {item["source"]: item for item in api.get("/api/bo/knowledge/documents").json()}
    assert documents["fee-refund-policy.docx"]["has_file"] and not documents["no-existe.pdf"]["has_file"]
    found = api.post("/api/bo/knowledge/search", json={"query": "plazos", "as_of": "2025-03-01"}).json()
    assert found[0]["as_of"] == "2025-03-01"
    assert api.get("/api/bo/knowledge/files/fee-refund-policy.docx").status_code == 200
    assert api.get("/api/bo/knowledge/files/..%2F..%2Fpyproject.toml").status_code == 404


def create_app_for(ops):
    return create_bff(ops)
