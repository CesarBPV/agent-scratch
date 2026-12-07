"""Implementaciones de prueba de los puertos: sin red, Foundry ni base vectorial."""

from collections.abc import Iterator

from agent.domain.errors import AgentError, ErrorKind
from agent.domain.evaluation import Verdict
from agent.domain.guardrail import GuardLayer, GuardVerdict
from agent.domain.knowledge import Chunk, Citation, SearchHit
from agent.domain.models import (
    AgentReply,
    AnswerDelta,
    Intent,
    IntentDetected,
    Message,
    ModelEvent,
    ModelResult,
    RewriteResult,
    ToolCall,
    ToolDefinition,
    ToolRequest,
    ToolResult,
    ToolStatus,
    Usage,
)


class FakeChatModel:
    # ponytail: heurística naive por palabras clave, solo para tests
    RULES = [
        (Intent.SENSITIVE_ACTION, ("bloque", "robaron", "robo", "perdí", "registrar reclamo")),
        (Intent.DATA_QUERY, ("mis movimientos", "estado de mi reclamo", "estado del reclamo")),
        (Intent.PRODUCT_QUESTION, ("fraude", "contracargo", "plazo", "reclamo", "no reconozco")),
        (Intent.GREETING, ("hola", "buenos", "buenas", "gracias", "adiós")),
    ]

    def __init__(self, sources: list[int] | None = None) -> None:
        self.sources = sources or []  # los números de fragmento que "cita" en cada respuesta

    def complete(self, messages: list[Message], tools: list[ToolDefinition] = ()) -> ModelResult | ToolRequest:
        text = messages[-1]["content"].lower()
        intent = next(
            (intent for intent, words in self.RULES if any(word in text for word in words)), Intent.OUT_OF_SCOPE
        )
        reply = AgentReply(intent=intent, answer=f"[fake] intención detectada: {intent}", sources=self.sources)
        usage = Usage(models=["fake"], llm_calls=1, prompt_tokens=10, completion_tokens=5)
        return ModelResult(reply=reply, usage=usage)

    def stream(self, messages: list[Message], tools: list[ToolDefinition] = ()) -> Iterator[ModelEvent]:
        result = self.complete(messages, tools)
        if isinstance(result, ModelResult):
            yield IntentDetected(intent=result.reply.intent)
            for word in result.reply.answer.split(" "):  # una palabra por evento, como un modelo que va escribiendo
                yield AnswerDelta(text=f"{word} ")
        yield result

    def rewrite(self, messages: list[Message]) -> RewriteResult:
        usage = Usage(models=["fake"], llm_calls=1, prompt_tokens=8, completion_tokens=4)
        return RewriteResult(query=f"[reescrita] {messages[-1]['content']}", usage=usage)


class RecordingChatModel(FakeChatModel):
    def __init__(self, sources: list[int] | None = None) -> None:
        super().__init__(sources)
        self.calls: list[list[Message]] = []
        self.rewrites: list[list[Message]] = []

    def complete(self, messages: list[Message], tools: list[ToolDefinition] = ()) -> ModelResult | ToolRequest:
        self.calls.append(messages)
        return super().complete(messages, tools)

    def rewrite(self, messages: list[Message]) -> RewriteResult:
        self.rewrites.append(messages)
        return super().rewrite(messages)


class FailingChatModel:
    def __init__(self, kind: ErrorKind) -> None:
        self.kind = kind

    def complete(self, messages: list[Message], tools: list[ToolDefinition] = ()) -> ModelResult:
        raise AgentError(self.kind, "falla simulada")

    def stream(self, messages: list[Message], tools: list[ToolDefinition] = ()) -> Iterator[ModelEvent]:
        raise AgentError(self.kind, "falla simulada")


class InterruptedChatModel(FakeChatModel):
    """Empieza a responder y se corta a la mitad, como una conexión que se cae."""

    def stream(self, messages: list[Message], tools: list[ToolDefinition] = ()) -> Iterator[ModelEvent]:
        yield IntentDetected(intent=Intent.PRODUCT_QUESTION)
        yield AnswerDelta(text="El plazo es ")
        raise AgentError(ErrorKind.UPSTREAM, "se cortó la respuesta")


class ToolCallingChatModel(FakeChatModel):
    """Pide las mismas tools durante `rounds` vueltas y después responde con el último resultado, como un modelo que consulta."""

    def __init__(self, *calls: ToolCall, rounds: int = 1) -> None:
        super().__init__()
        self.tool_calls, self.rounds = list(calls), rounds
        self.received: list[list[Message]] = []
        self.offered: list[list[ToolDefinition]] = []  # las tools que el agente le ofreció en cada llamada

    def complete(self, messages: list[Message], tools: list[ToolDefinition] = ()) -> ModelResult | ToolRequest:
        self.received.append(list(messages))
        self.offered.append(list(tools))
        if len(self.received) <= self.rounds:
            return ToolRequest(calls=self.tool_calls, usage=Usage(models=["fake"], llm_calls=1, prompt_tokens=20, completion_tokens=6))
        reply = AgentReply(intent=Intent.DATA_QUERY, answer=f"[fake] la tool dijo: {messages[-1]['content']}", sources=[])
        return ModelResult(reply=reply, usage=Usage(models=["fake"], llm_calls=1, prompt_tokens=30, completion_tokens=8))


class FakeTools:
    """Una consulta y una acción sensible del dominio fees. Anota qué tools se ejecutaron de verdad."""

    DEFINITIONS = [
        ToolDefinition(name="get_charged_fees", description="Comisiones cobradas al cliente.",
                       parameters={"type": "object", "properties": {"customer_id": {"type": "string"}}}, sensitive=False),
        ToolDefinition(name="request_fee_refund", description="Pide la devolución de una comisión.",
                       parameters={"type": "object", "properties": {"fee_id": {"type": "string"}}}, sensitive=True),
    ]

    def __init__(self, definitions: list[ToolDefinition] | None = None) -> None:
        self._definitions = self.DEFINITIONS if definitions is None else definitions
        self.executed: list[str] = []

    def definitions(self) -> list[ToolDefinition]:
        return self._definitions

    def call(self, call: ToolCall) -> ToolResult:
        self.executed.append(call.name)
        return ToolResult(call=call, status=ToolStatus.OK, content='{"result": [{"id": "FEE-4002", "refundable": true}]}')


class FlakyTools(FakeTools):
    """Falla por conexión las primeras `failures` llamadas, como un MCP que se está reiniciando."""

    def __init__(self, failures: int) -> None:
        super().__init__()
        self.failures, self.attempts = failures, 0

    def call(self, call: ToolCall) -> ToolResult:
        self.attempts += 1
        if self.attempts <= self.failures:
            raise AgentError(ErrorKind.UPSTREAM, "no se pudo llamar al MCP: ConnectError")
        return super().call(call)


class FakeEmbedder:
    DIM = 8

    def __init__(self) -> None:
        self.calls: list[int] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(len(texts))
        return [[float(len(text))] * self.DIM for text in texts]


class FakeKnowledgeBase:
    """Devuelve siempre los mismos chunks, en orden, y anota qué se buscó."""

    def __init__(self, chunks: list[Chunk] | None = None) -> None:
        self.indexed = chunks or []
        self.queries: list[str] = []
        self.as_of: list = []

    def publish(self, chunks: list[Chunk]) -> None:
        self.indexed = chunks

    def count(self) -> int:
        return len(self.indexed)

    def chunks(self) -> list[Chunk]:
        return list(self.indexed)

    def search(self, text: str, vector: list[float], top_k: int, as_of=None) -> list[SearchHit]:
        self.queries.append(text)
        self.as_of.append(as_of)
        return [SearchHit(chunk=chunk, score=1.0) for chunk in self.indexed[:top_k]]


class FakeJudge:
    """Pone siempre la misma nota y anota qué preguntas calificó."""

    def __init__(self) -> None:
        self.questions: list[str] = []

    def evaluate(self, question: str, fragments: list[SearchHit], answer: str, cited: list[Citation]) -> Verdict:
        self.questions.append(question)
        return Verdict(groundedness=4, relevance=5, citation_correct=1.0, judge="fake")


class FakeGuardrail:
    """S12: bloquea un mensaje o una respuesta que contenga alguna de las palabras dadas, y anota lo que revisó."""

    def __init__(self, input_words: tuple[str, ...] = (), output_words: tuple[str, ...] = ()) -> None:
        self.input_words, self.output_words = input_words, output_words
        self.inputs: list[str] = []
        self.outputs: list[tuple[str, str]] = []

    def check_input(self, message: str) -> GuardVerdict:
        self.inputs.append(message)
        return _verdict(GuardLayer.INPUT, "injection", any(word in message.lower() for word in self.input_words))

    def check_output(self, message: str, answer: str) -> GuardVerdict:
        self.outputs.append((message, answer))
        return _verdict(GuardLayer.OUTPUT, "leak", any(word in answer.lower() for word in self.output_words))


def _verdict(layer: GuardLayer, question: str, hit: bool) -> GuardVerdict:
    return GuardVerdict(layer=layer, scores={question: 0.9 if hit else 0.1}, flagged=[question] if hit else [])