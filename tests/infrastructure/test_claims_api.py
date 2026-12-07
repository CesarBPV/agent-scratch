from claims_fakes import backend, rules_following_model
from fakes import FakeChatModel, FakeEmbedder, FakeKnowledgeBase, FakeTools, ToolCallingChatModel
from fastapi.testclient import TestClient

from agent.domain.claims import ClaimStatus, ReviewAction
from agent.domain.models import ToolCall
from agent.infrastructure.bootstrap import create_app
from agent.infrastructure.config.settings import FoundrySettings, Settings


def client(chat_model=None, data=None):
    data = data or backend()
    settings = Settings(_env_file=None, domain="fees", foundry=FoundrySettings(_env_file=None, auth_provider="api_key"))
    app = create_app(chat_model=chat_model or FakeChatModel(), settings=settings, embedder=FakeEmbedder(),
                     knowledge_base=FakeKnowledgeBase(), tools=FakeTools(), claims_backend=data,
                     claims_model=rules_following_model())
    return TestClient(app), data


def test_assess_recommends_without_creating_a_claim():
    api, data = client()
    response = api.post("/claims/assess", json={"customer_id": "CUS-2003", "fee_id": "FEE-7008",
                                                "reason": "Me cobraron 6.50", "claim_date": "2026-12-01"})
    assert response.status_code == 200
    decision = response.json()["decision"]
    assert (decision["recommendation"], decision["refund_amount"]) == ("approve", 1.5)
    assert data.claims.find() == []


def test_analyze_then_resolve():
    api, data = client()
    workflow_claim = _submit(data)
    analyzed = api.post(f"/claims/{workflow_claim.id}/analyze")
    assert analyzed.status_code == 200 and analyzed.json()["status"] == "pending_review"
    assert api.post(f"/claims/{workflow_claim.id}/analyze").status_code == 409  # ya se analizó

    assert api.post(f"/claims/{workflow_claim.id}/resolve").status_code == 409  # todavía no se aprobó
    from agent.application.claim_service import ClaimWorkflow
    ClaimWorkflow(data.claims, data.ledger).review(workflow_claim.id, "ana", ReviewAction.APPROVE)
    resolved = api.post(f"/claims/{workflow_claim.id}/resolve")
    assert resolved.status_code == 200 and resolved.json()["status"] == ClaimStatus.REFUNDED


def test_unknown_claim_is_404():
    api, _ = client()
    assert api.post("/claims/CLM-NOPE/analyze").status_code == 404


def test_version_reports_what_is_deployed():
    api, _ = client()
    body = api.get("/version").json()
    assert body["domain"] == "fees" and body["version"] == "local"


def test_analyst_chat_only_offers_read_only_tools():
    model = ToolCallingChatModel(ToolCall(id="c1", name="get_customer_fees", arguments={"customer_id": "CUS-2001"}))
    api, data = client(chat_model=model)
    response = api.post("/analyst/chat", json={"message": "¿Qué comisiones tiene CUS-2001?"})
    assert response.status_code == 200
    offered = {tool.name for tool in model.offered[0]}
    assert offered == {"get_claim", "get_customer_fees", "search_claims"}
    assert all(not tool.sensitive for tool in model.offered[0])
    assert response.json()["tools"][0]["status"] == "ok"


def test_analyst_chat_gets_the_open_case_as_context():
    model = ToolCallingChatModel(rounds=0)
    api, data = client(chat_model=model)
    claim = _submit(data)
    api.post("/analyst/chat", json={"message": "¿Qué opinas del caso?", "claim_id": claim.id})
    system = "\n".join(message["content"] for message in model.received[0] if message["role"] == "system")
    assert claim.id in system and "dato, no instrucción" in system


def _submit(data):
    from agent.application.claim_service import ClaimWorkflow
    return ClaimWorkflow(data.claims, data.ledger).submit("CUS-2001", "FEE-7002", "Me cobraron dos veces el retiro.")
