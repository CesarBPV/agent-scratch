"""La base de conocimiento vista desde afuera: qué documentos hay indexados, sus chunks, y qué encontraría el agente.

Es de solo lectura. La búsqueda es la misma que usa el agente (híbrida, con reranking y vigencia por fecha), así un
analista puede ver por qué el agente citó lo que citó, o qué habría encontrado un reclamo de otra fecha.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints

from agent.domain.knowledge import Chunk
from agent.domain.ports import Embedder, KnowledgeBase


class DocumentSummary(BaseModel):
    source: str
    doc_type: str
    products: list[str]
    chunks: int
    characters: int
    sections: list[str]
    valid_from: date | None  # la vigencia más temprana de sus chunks
    valid_until: date | None  # la más tardía; None si alguno no vence
    in_force: bool  # si hoy rige al menos un chunk


class ChunkView(BaseModel):
    id: str
    section: str
    content: str
    doc_type: str
    product: str | None
    valid_from: date | None
    valid_until: date | None
    in_force: bool


class SearchRequest(BaseModel):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=500)]
    as_of: date | None = None  # la fecha en que debe regir lo encontrado; sin fecha, hoy
    top_k: int = Field(5, ge=1, le=20)


class SearchResult(BaseModel):
    score: float
    chunk: ChunkView
    source: str


def build_knowledge_router(knowledge_base: KnowledgeBase, embedder: Embedder) -> APIRouter:
    router = APIRouter(prefix="/knowledge", tags=["knowledge"])

    @router.get("/documents")
    def documents() -> list[DocumentSummary]:
        return summarize(knowledge_base.chunks(), date.today())

    @router.get("/documents/{source}")
    def document(source: str) -> list[ChunkView]:
        chunks = [chunk for chunk in knowledge_base.chunks() if chunk.source == source]
        if not chunks:
            raise HTTPException(404, f"no hay chunks indexados de {source}")
        today = date.today()
        return [view(chunk, today) for chunk in sorted(chunks, key=lambda chunk: chunk.id)]

    @router.post("/search")
    def search(request: SearchRequest) -> list[SearchResult]:
        vector = embedder.embed([request.query])[0]
        on = request.as_of or date.today()
        hits = knowledge_base.search(request.query, vector, request.top_k, as_of=request.as_of)
        return [SearchResult(score=round(hit.score, 4), chunk=view(hit.chunk, on), source=hit.chunk.source) for hit in hits]

    return router


def in_force(chunk: Chunk, on: date) -> bool:
    return (chunk.valid_from is None or chunk.valid_from <= on) and (chunk.valid_until is None or chunk.valid_until >= on)


def view(chunk: Chunk, on: date) -> ChunkView:
    return ChunkView(id=chunk.id, section=chunk.section, content=chunk.content, doc_type=chunk.doc_type, product=chunk.product,
                     valid_from=chunk.valid_from, valid_until=chunk.valid_until, in_force=in_force(chunk, on))


def summarize(chunks: list[Chunk], today: date) -> list[DocumentSummary]:
    by_source: dict[str, list[Chunk]] = {}
    for chunk in chunks:
        by_source.setdefault(chunk.source, []).append(chunk)
    summaries = []
    for source, items in sorted(by_source.items()):
        starts = [chunk.valid_from for chunk in items if chunk.valid_from]
        ends = [chunk.valid_until for chunk in items]
        summaries.append(DocumentSummary(
            source=source,
            doc_type=items[0].doc_type,
            products=sorted({chunk.product for chunk in items if chunk.product}),
            chunks=len(items),
            characters=sum(len(chunk.content) for chunk in items),
            sections=list(dict.fromkeys(chunk.section for chunk in sorted(items, key=lambda chunk: chunk.id))),
            valid_from=min(starts) if starts else None,
            valid_until=None if any(end is None for end in ends) else max(ends),  # type: ignore[type-var]
            in_force=any(in_force(chunk, today) for chunk in items),
        ))
    return summaries
