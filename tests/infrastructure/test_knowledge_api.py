from datetime import date

from fakes import FakeChatModel, FakeEmbedder, FakeKnowledgeBase, FakeTools
from fastapi.testclient import TestClient

from agent.domain.knowledge import Chunk
from agent.infrastructure.api.knowledge_routes import summarize
from agent.infrastructure.bootstrap import create_app
from agent.infrastructure.config.settings import FoundrySettings, Settings


def chunk(id: str, source: str, section: str, valid_from=None, valid_until=None) -> Chunk:
    return Chunk(id=id, content=f"texto de {section}", doc_type="tariff", section=section, source=source,
                 valid_from=valid_from, valid_until=valid_until, product="transfers")


CHUNKS = [
    chunk("t-2024-1", "transfers-2024.pdf", "Interbancaria", date(2024, 1, 1), date(2024, 12, 31)),
    chunk("t-2025-1", "transfers-2025.pdf", "Interbancaria", date(2025, 1, 1)),
    chunk("t-2025-2", "transfers-2025.pdf", "Inmediata", date(2025, 1, 1)),
]


def client(knowledge_base: FakeKnowledgeBase) -> TestClient:
    settings = Settings(_env_file=None, domain="fees", foundry=FoundrySettings(_env_file=None, auth_provider="api_key"))
    settings.claims.enabled = False
    return TestClient(create_app(chat_model=FakeChatModel(), settings=settings, embedder=FakeEmbedder(),
                                 knowledge_base=knowledge_base, tools=FakeTools()))


def test_documents_are_summarized_with_their_validity():
    summaries = {summary.source: summary for summary in summarize(CHUNKS, date(2026, 12, 7))}
    old, current = summaries["transfers-2024.pdf"], summaries["transfers-2025.pdf"]
    assert (old.chunks, old.in_force, old.valid_until) == (1, False, date(2024, 12, 31))
    assert (current.chunks, current.in_force, current.valid_until) == (2, True, None)
    assert current.sections == ["Interbancaria", "Inmediata"]


def test_document_chunks_and_unknown_document():
    api = client(FakeKnowledgeBase(CHUNKS))
    chunks = api.get("/knowledge/documents/transfers-2025.pdf").json()
    assert [item["id"] for item in chunks] == ["t-2025-1", "t-2025-2"] and all(item["in_force"] for item in chunks)
    assert api.get("/knowledge/documents/otro.pdf").status_code == 404


def test_search_uses_the_agent_retrieval_with_a_date():
    knowledge_base = FakeKnowledgeBase(CHUNKS)
    api = client(knowledge_base)
    results = api.post("/knowledge/search", json={"query": "transferencia interbancaria", "as_of": "2024-06-01",
                                                  "top_k": 2}).json()
    assert len(results) == 2 and results[0]["source"] == "transfers-2024.pdf"
    assert results[0]["chunk"]["in_force"] is True  # vigente en la fecha pedida, no hoy
    assert knowledge_base.as_of == [date(2024, 6, 1)]
