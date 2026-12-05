from enum import StrEnum
from typing import Annotated, Any, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from agent.domain.guardrail import GuardLayer
from agent.domain.knowledge import Citation, SearchHit

Message = dict[str, Any]  # formato OpenAI; desde S6 también el pedido de tools del modelo y role "tool"


class Intent(StrEnum):
    PRODUCT_QUESTION = "product_question"  # T2: RAG
    DATA_QUERY = "data_query"  # T3: tool MCP
    SENSITIVE_ACTION = "sensitive_action"  # T3: HITL
    GREETING = "greeting"
    OUT_OF_SCOPE = "out_of_scope"


def _not_blank(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("no puede estar vacío")
    return value


class AgentReply(BaseModel):
    """Respuesta final del modelo (structured output). Su JSON schema y descriptions se envían al modelo."""

    model_config = ConfigDict(extra="forbid")

    # el modelo escribe los campos en este orden: con streaming, intent llega antes que answer y sources al final
    intent: Intent = Field(description="Intención del último mensaje del cliente.")
    # validación posterior y no en el schema: el modo strict no admite todo JSON Schema (p. ej. minLength)
    answer: Annotated[str, AfterValidator(_not_blank)] = Field(
        description="Respuesta al cliente en español, breve y clara."
    )
    sources: list[int] = Field(
        description="Números de los fragmentos del contexto que usaste para responder, por ejemplo [1, 3]. "
        "Lista vacía si no usaste ninguno."
    )


class SearchQuery(BaseModel):
    """Pregunta reescrita para buscar en el corpus (structured output del rewrite)."""

    model_config = ConfigDict(extra="forbid")

    query: Annotated[str, AfterValidator(_not_blank)] = Field(
        description="La última pregunta del cliente reescrita para que se entienda sola, sin leer la conversación."
    )


class Usage(BaseModel):
    """Consumo de un turno. Es sumable porque desde T2 un turno hace varias llamadas al modelo."""

    models: list[str] = []
    llm_calls: int = 0
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def __add__(self, other: Self) -> Self:
        return type(self)(
            models=list(dict.fromkeys(self.models + other.models)),
            llm_calls=self.llm_calls + other.llm_calls,
            latency_ms=self.latency_ms + other.latency_ms,
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
        )


class ModelResult(BaseModel):
    """Una llamada al modelo: respuesta tipada + consumo."""

    reply: AgentReply
    usage: Usage


class RewriteResult(BaseModel):
    """Una llamada de rewrite: la pregunta para buscar + consumo."""

    query: str
    usage: Usage


class ToolDefinition(BaseModel):
    """Una tool que el agente ofrece al modelo. Es todo lo que el modelo sabe de ella."""

    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema de los argumentos
    sensitive: bool  # cambia algo en el banco: no se ejecuta sin aprobación humana (S8)


class ToolCall(BaseModel):
    """El modelo pide ejecutar una tool. En streaming, también avisa qué tool se va a usar."""

    id: str
    name: str
    arguments: dict[str, Any]


class ToolStatus(StrEnum):
    OK = "ok"
    ERROR = "error"  # la tool respondió con un error de negocio, o no existe
    PENDING_APPROVAL = "pending_approval"  # acción sensible: espera la decisión del asesor, no se ejecutó
    REJECTED = "rejected"  # S8: el asesor rechazó la acción sensible, no se ejecutó


class Decision(StrEnum):
    """Lo que decide el asesor sobre una acción sensible pendiente (S8)."""

    APPROVE = "approve"
    REJECT = "reject"


class ToolResult(BaseModel):
    """Qué pasó con una tool pedida. content vuelve al modelo como observación."""

    call: ToolCall
    status: ToolStatus
    content: str


class ToolRequest(BaseModel):
    """Una llamada al modelo que, en vez de responder, pidió tools."""

    calls: list[ToolCall]
    usage: Usage


class AgentTurn(BaseModel):
    """Resultado de un turno, con las fuentes que citó, las tools que usó y la acción que espera al asesor."""

    reply: AgentReply
    usage: Usage
    citations: list[Citation] = []
    tools: list[ToolResult] = []
    pending_action: ToolCall | None = None  # S8: la acción sensible que pidió el modelo y espera al asesor
    hits: list[SearchHit] = []  # lo que se recuperó: lo usan la evaluación y el juez; no sale en la API
    blocked: GuardLayer | None = None  # S12: el guardrail que reemplazó la respuesta por REFUSAL, si alguno lo hizo


class IntentDetected(BaseModel):
    """Streaming: ya se sabe la intención, antes de que empiece el texto de la respuesta."""

    intent: Intent


class AnswerDelta(BaseModel):
    """Streaming: un pedazo nuevo de la respuesta, mientras el modelo la escribe."""

    text: str


# lo que entrega ChatModel.stream; el último es ModelResult (respondió) o ToolRequest (pidió tools)
type ModelEvent = IntentDetected | AnswerDelta | ModelResult | ToolRequest
class Skill(BaseModel):
    """Cómo trabaja el agente en su dominio (S7): instrucciones, las tools que puede usar y cuándo debe parar."""

    name: str
    instructions: str
    tools: list[str]  # lista blanca: además del dominio que filtra el MCP, la skill decide qué tools ve el modelo
    max_tool_rounds: int = Field(ge=1)  # criterio de terminación: vueltas de tools sin responder antes de cortar


# lo que entrega AgentRuntime.run: los eventos del modelo y de cada tool; el último es ModelResult, con el consumo total
type RuntimeEvent = IntentDetected | AnswerDelta | ToolCall | ToolResult | ModelResult
# lo que entrega ChatService.handle_stream: cada tool pedida y su resultado, después la respuesta; el último es AgentTurn
type TurnEvent = IntentDetected | AnswerDelta | ToolCall | ToolResult | AgentTurn