"""Puertos: lo que el dominio necesita del mundo exterior. Las implementaciones viven en infrastructure."""

from collections.abc import Callable, Iterator
from datetime import date
from typing import Protocol

from agent.domain.claims import (
    CaseEvent,
    Claim,
    ClaimStatus,
    EvalCaseResult,
    EvalRun,
    EvalSchedule,
    LedgerCustomer,
    LedgerFee,
    LedgerTransaction,
    Resolution,
)
from agent.domain.evaluation import Verdict
from agent.domain.guardrail import GuardVerdict
from agent.domain.knowledge import Chunk, Citation, SearchHit
from agent.domain.models import (
    Message,
    ModelEvent,
    ModelResult,
    RewriteResult,
    RuntimeEvent,
    ToolCall,
    ToolDefinition,
    ToolRequest,
    ToolResult,
)


class ChatModel(Protocol):
    """Modelo de lenguaje. T1: Foundry directo; T3: Microsoft Agent Framework."""

    def complete(self, messages: list[Message], tools: list[ToolDefinition]) -> ModelResult | ToolRequest:
        """La respuesta tipada, o el pedido de tools si el modelo necesita datos antes de responder (S6)."""
        ...

    def stream(self, messages: list[Message], tools: list[ToolDefinition]) -> Iterator[ModelEvent]:
        """Igual que complete, pero entrega la respuesta mientras se escribe. El último evento es ModelResult o ToolRequest."""
        ...


class AgentRuntime(Protocol):
    """Quién conduce el turno: llama al modelo, ejecuta cada tool que pide con run_tool y sigue hasta que responde.

    S6: el ciclo ReAct propio sobre ChatModel. S7: Microsoft Agent Framework. Las reglas no viajan al runtime: qué tools
    ve el modelo, cuántas vueltas puede dar y qué pasa con una acción sensible las decide ChatService.
    """

    def run(
        self,
        messages: list[Message],
        tools: list[ToolDefinition],
        run_tool: Callable[[ToolCall], ToolResult],
        max_rounds: int,
    ) -> Iterator[RuntimeEvent]:
        """Si el modelo pide tools max_rounds veces seguidas sin responder, AgentError INVALID_OUTPUT."""
        ...


class Tools(Protocol):
    """Las tools del dominio. S6: un servidor MCP, el mock local o el compartido."""

    def definitions(self) -> list[ToolDefinition]: ...

    def call(self, call: ToolCall) -> ToolResult:
        """Ejecuta la tool. Un error de negocio vuelve como ToolStatus.ERROR: también es información para el modelo."""
        ...


class QueryRewriter(Protocol):
    """Reescribe una pregunta de seguimiento para que se entienda sin el historial. S4: el mismo modelo de chat."""

    def rewrite(self, messages: list[Message]) -> RewriteResult: ...


class ConversationStore(Protocol):
    """Historial por sesión y la acción sensible que espera al asesor (S8). T1: memoria; T4: Cosmos DB."""

    def get(self, session_id: str) -> list[Message]: ...
    def append(self, session_id: str, message: Message) -> None: ...
    def pending(self, session_id: str) -> ToolCall | None: ...
    def set_pending(self, session_id: str, call: ToolCall | None) -> None:
        """Guarda la acción que espera al asesor; None la quita. Hay a lo más una por sesión."""
        ...


class Embedder(Protocol):
    """Texto → vector. T2: Foundry text-embedding-3-small."""

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class KnowledgeBase(Protocol):
    """Índice de conocimiento. Qdrant en modo local o Azure AI Search, según KNOWLEDGE_BASE."""

    def publish(self, chunks: list[Chunk]) -> None:
        """Reemplaza todos los chunks de cada fuente publicada."""
        ...

    def count(self) -> int: ...

    def chunks(self) -> list[Chunk]:
        """Todos los chunks indexados, sin vectores: para explorar la base desde el backoffice."""
        ...

    def search(self, text: str, vector: list[float], top_k: int, as_of: date | None = None) -> list[SearchHit]:
        """Los top_k chunks vigentes más relevantes para la pregunta, del más al menos relevante.

        as_of: la fecha en la que deben estar vigentes (un reclamo pregunta por el tarifario del día del cobro). Sin
        as_of, hoy.
        """
        ...


class Judge(Protocol):
    """Califica una respuesta contra los fragmentos que vio el modelo. S5: G-Eval o decision-1, según JUDGE."""

    def evaluate(self, question: str, fragments: list[SearchHit], answer: str, cited: list[Citation]) -> Verdict: ...


class Guardrail(Protocol):
    """S12: revisa lo que entra y lo que sale del agente. Mientras se atiende al cliente, no después."""

    def check_input(self, message: str) -> GuardVerdict:
        """Antes de buscar y de llamar al modelo: un ataque no llega ni al corpus ni a las tools."""
        ...

    def check_output(self, message: str, answer: str) -> GuardVerdict:
        """Antes de guardar y entregar la respuesta: una fuga no llega al cliente."""
        ...

class FeeLedger(Protocol):
    """El core bancario visto por los reclamos: clientes, operaciones y comisiones cobradas. Sintético, en Cosmos."""

    def customers(self) -> list[LedgerCustomer]: ...
    def customer(self, customer_id: str) -> LedgerCustomer | None: ...
    def fees(self, customer_id: str) -> list[LedgerFee]: ...
    def fee(self, customer_id: str, fee_id: str) -> LedgerFee | None: ...
    def transactions(self, customer_id: str) -> list[LedgerTransaction]: ...
    def save_fee(self, fee: LedgerFee) -> None: ...


class ClaimRepository(Protocol):
    """Los expedientes y su línea de tiempo. save con etag es concurrencia optimista: si otro lo cambió, CONFLICT."""

    def get(self, claim_id: str) -> Claim | None: ...
    def find(self, statuses: set[ClaimStatus] | None = None, customer_id: str | None = None, limit: int = 500) -> list[Claim]: ...
    def create(self, claim: Claim) -> Claim: ...
    def save(self, claim: Claim) -> Claim:
        """Guarda si nadie lo cambió desde que se leyó (claim.etag); devuelve el expediente con su etag nuevo."""
        ...

    def add_events(self, events: list[CaseEvent]) -> None: ...
    def events(self, claim_id: str) -> list[CaseEvent]: ...


class RefundGateway(Protocol):
    """Ejecuta la devolución en el banco. Solo la llama el código después de la aprobación del analista."""

    def refund(self, fee: LedgerFee, amount: float, reason: str) -> Resolution: ...


class EvalStore(Protocol):
    """Corridas de evaluación, sus resultados por caso y el horario de las programadas."""

    def save_run(self, run: EvalRun) -> None: ...
    def get_run(self, run_id: str) -> EvalRun | None: ...
    def runs(self, limit: int = 50) -> list[EvalRun]: ...
    def save_results(self, results: list[EvalCaseResult]) -> None: ...
    def results(self, run_id: str) -> list[EvalCaseResult]: ...
    def schedule(self) -> EvalSchedule: ...
    def save_schedule(self, schedule: EvalSchedule) -> EvalSchedule: ...


class WorkQueue(Protocol):
    """Una cola de trabajo con entrega al menos una vez: un mensaje que no se borra vuelve a aparecer."""

    def send(self, body: dict) -> None: ...
    def receive(self, max_messages: int, visibility_timeout_s: int) -> list["QueuedMessage"]: ...
    def delete(self, message: "QueuedMessage") -> None: ...
    def depth(self) -> int: ...


class QueuedMessage(Protocol):
    body: dict
    dequeue_count: int
