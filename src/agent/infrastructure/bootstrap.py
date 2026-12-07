"""Composition root: conecta cada puerto del dominio con su implementación.

Arranque: uv run uvicorn agent.infrastructure.bootstrap:create_app --factory --reload
"""

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from azure.cosmos import CosmosClient
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from azure.monitor.opentelemetry import configure_azure_monitor
from fastapi import FastAPI

from agent.application.chat_service import ChatService
from agent.application.claim_analysis import ClaimAnalyzer, StructuredModel
from agent.application.claim_service import ClaimProcessor, ClaimWorkflow
from agent.domain.claims import LedgerCustomer, LedgerFee, LedgerTransaction
from agent.domain.errors import AgentError
from agent.domain.ports import (
    AgentRuntime,
    ClaimRepository,
    ConversationStore,
    Embedder,
    EvalStore,
    FeeLedger,
    Guardrail,
    Judge,
    KnowledgeBase,
    Tools,
)
from agent.infrastructure.api.claims_routes import VersionResponse, build_claims_router
from agent.infrastructure.api.knowledge_routes import build_knowledge_router
from agent.infrastructure.api.routes import agent_error_handler, build_router
from agent.infrastructure.claims.ledger_tools import LedgerTools
from agent.infrastructure.claims.refunds import LedgerRefundGateway
from agent.infrastructure.config.settings import (
    AgentRuntimeKind,
    CosmosSettings,
    FoundrySettings,
    GuardrailKind,
    JudgeKind,
    KnowledgeBaseKind,
    McpSettings,
    Settings,
)
from agent.infrastructure.evaluation.decision_judge import DecisionJudge
from agent.infrastructure.evaluation.geval_judge import GEvalJudge
from agent.infrastructure.evaluation.panel_judge import PanelJudge
from agent.infrastructure.guardrails.decision_guardrail import DecisionGuardrail
from agent.infrastructure.llm.agent_framework_runtime import AgentFrameworkRuntime
from agent.infrastructure.llm.credentials import build_credential
from agent.infrastructure.llm.decision_client import DecisionClient
from agent.infrastructure.llm.foundry_chat_model import FoundryChatModel
from agent.infrastructure.llm.foundry_embedder import FoundryEmbedder
from agent.infrastructure.mcp.mcp_tools import McpTools
from agent.infrastructure.persistence.cosmos_claims import CosmosClaimRepository, CosmosEvalStore, CosmosFeeLedger
from agent.infrastructure.persistence.cosmos_store import CosmosConversationStore
from agent.infrastructure.persistence.in_memory_claims import InMemoryClaimRepository, InMemoryEvalStore, InMemoryFeeLedger
from agent.infrastructure.persistence.in_memory_store import InMemoryConversationStore
from agent.infrastructure.prompts.loader import PROMPTS_DIR, load_prompt
from agent.infrastructure.search.azure_search_knowledge_base import AzureSearchKnowledgeBase
from agent.infrastructure.search.qdrant_knowledge_base import QdrantKnowledgeBase
from agent.infrastructure.skills.loader import load_skill
from agent.infrastructure.tariff.loader import has_tariff, load_tariff

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("azure").setLevel(logging.WARNING)  # el SDK registra cada petición HTTP con sus headers en INFO
log = logging.getLogger(__name__)


def _require_endpoint(foundry: FoundrySettings) -> None:
    if not foundry.endpoint:
        raise RuntimeError("Falta FOUNDRY_ENDPOINT. Copia .env.example a .env y complétalo.")
    log.info("Foundry auth provider: %s", foundry.auth_provider)


def build_chat_model(foundry: FoundrySettings, deployment: str | None = None) -> FoundryChatModel:
    _require_endpoint(foundry)
    return FoundryChatModel(
        endpoint=foundry.endpoint,
        credential=build_credential(foundry.auth_provider, foundry.api_key),
        deployment=deployment or foundry.deployment,
        timeout_s=foundry.timeout_s,
        max_retries=foundry.max_retries,
    )


def build_embedder(foundry: FoundrySettings) -> Embedder:
    _require_endpoint(foundry)
    return FoundryEmbedder(
        endpoint=foundry.endpoint,
        credential=build_credential(foundry.auth_provider, foundry.api_key),
        deployment=foundry.embedding_deployment,
        timeout_s=foundry.timeout_s,
        max_retries=foundry.max_retries,
    )


def build_knowledge_base(settings: Settings, kind: KnowledgeBaseKind | None = None) -> KnowledgeBase:
    match kind or settings.knowledge_base:
        case KnowledgeBaseKind.LOCAL:
            return QdrantKnowledgeBase(settings.ingest.data_dir / "index" / settings.domain, collection=settings.domain)
        case KnowledgeBaseKind.AZURE_SEARCH:
            search = settings.search
            if not (search.endpoint and search.index):
                raise RuntimeError("KNOWLEDGE_BASE=azure_search requiere SEARCH_ENDPOINT y SEARCH_INDEX en .env.")
            # siempre Entra ID: az login en local, Managed Identity desplegado
            return AzureSearchKnowledgeBase(search.endpoint, search.index, DefaultAzureCredential())


def build_ready_knowledge_base(settings: Settings) -> KnowledgeBase:
    """La base de KNOWLEDGE_BASE, ya publicada: con 0 chunks el agente no arranca, en vez de responder sin fuentes."""
    knowledge_base = build_knowledge_base(settings)
    chunks = knowledge_base.count()
    if not chunks:
        raise RuntimeError(
            f"La base de conocimiento ({settings.knowledge_base}: {knowledge_base}) está vacía. "
            "Publica los chunks antes de levantar el agente: uv run ingest publish"
        )
    log.info("Knowledge base: %s · %s · %d chunks", settings.knowledge_base, knowledge_base, chunks)
    return knowledge_base


def build_tools(mcp: McpSettings, domain: str) -> Tools | None:
    """Las tools de tu dominio en el MCP de MCP_URL, ya listadas: sin MCP el agente no arranca. MCP_URL vacío: solo RAG."""
    if not mcp.url:
        return None
    # el compartido está detrás de Entra: az login en local, Managed Identity desplegado
    token = get_bearer_token_provider(DefaultAzureCredential(), mcp.scope) if mcp.scope else None
    tools = McpTools(mcp.url, domain, token)
    try:
        definitions = tools.definitions()
    except AgentError as error:
        raise RuntimeError(_mcp_hint(mcp)) from error
    log.info("MCP: %s · %d tools: %s", mcp.url, len(definitions), ", ".join(tool.name for tool in definitions))
    return tools


def build_store(cosmos: CosmosSettings) -> ConversationStore:
    """Dónde vive el historial. Con COSMOS_ENDPOINT, en el contenedor del equipo (sobrevive a reinicios y despliegues); si no, en memoria."""
    if not cosmos.endpoint:
        log.info("Conversation store: memoria (se pierde al reiniciar)")
        return InMemoryConversationStore()
    log.info("Conversation store: Cosmos DB %s/%s", cosmos.database, cosmos.container)
    return CosmosConversationStore(cosmos_container(cosmos))


def cosmos_container(cosmos: CosmosSettings):
    if not (cosmos.database and cosmos.container):
        raise RuntimeError("COSMOS_ENDPOINT requiere COSMOS_DATABASE y COSMOS_CONTAINER en .env.")
    # sin claves: la cuenta solo acepta Entra ID (az login en local, Managed Identity desplegado)
    client = CosmosClient(cosmos.endpoint, credential=DefaultAzureCredential())
    return client.get_database_client(cosmos.database).get_container_client(cosmos.container)


@dataclass(frozen=True)
class ClaimsBackend:
    """Dónde viven los reclamos, el ledger sintético y las evaluaciones: Cosmos, o memoria en tests y sin Azure."""

    claims: ClaimRepository
    ledger: FeeLedger
    evals: EvalStore


def load_ledger_file(path: Path) -> InMemoryFeeLedger:
    """El ledger sintético de dev/claims/ledger.json, en memoria. Sin el archivo (la imagen no lo lleva), vacío."""
    if not path.is_file():
        return InMemoryFeeLedger([], [], [])
    raw = json.loads(path.read_text(encoding="utf-8"))
    return InMemoryFeeLedger(
        [LedgerCustomer.model_validate(item) for item in raw["customers"]],
        [LedgerTransaction.model_validate(item) for item in raw["transactions"]],
        [LedgerFee.model_validate(item) for item in raw["fees"]],
    )


def build_claims_backend(settings: Settings, in_memory: bool = False) -> ClaimsBackend:
    if in_memory or not settings.cosmos.endpoint:
        log.info("Reclamos: en memoria, ledger de %s", settings.claims.ledger_file)
        return ClaimsBackend(InMemoryClaimRepository(), load_ledger_file(settings.claims.ledger_file), InMemoryEvalStore())
    container = cosmos_container(settings.cosmos)
    log.info("Reclamos: Cosmos DB %s/%s", settings.cosmos.database, settings.cosmos.container)
    return ClaimsBackend(CosmosClaimRepository(container), CosmosFeeLedger(container), CosmosEvalStore(container))


def claims_prompt(domain: str, name: str = "") -> str:
    path = PROMPTS_DIR / "claims" / f"{domain}{'-' + name if name else ''}.md"
    if not path.is_file():
        raise RuntimeError(f"El dominio {domain} no tiene el prompt de reclamos {path.name}.")
    return path.read_text(encoding="utf-8")


def build_claim_processor(
    settings: Settings,
    backend: ClaimsBackend,
    model: StructuredModel,
    embedder: Embedder,
    knowledge_base: KnowledgeBase,
    tools: Tools | None,
    guardrail: Guardrail | None,
) -> ClaimProcessor:
    analyzer = ClaimAnalyzer(
        ledger=backend.ledger, model=model, embedder=embedder, knowledge_base=knowledge_base,
        catalog=load_tariff(settings.domain), system_prompt=claims_prompt(settings.domain), top_k=settings.claims.top_k,
        guardrail=guardrail, agent_version=settings.agent_version,
    )
    workflow = ClaimWorkflow(backend.claims, backend.ledger)
    return ClaimProcessor(workflow, analyzer, LedgerRefundGateway(backend.ledger, tools))


def configure_telemetry(settings: Settings) -> bool:
    """S10: trazas y logs del agente al App Insights del equipo. Va antes de crear la app: así se instrumenta FastAPI."""
    if not settings.applicationinsights_connection_string:
        log.info("Telemetría: apagada (sin APPLICATIONINSIGHTS_CONNECTION_STRING)")
        return False
    configure_azure_monitor(
        connection_string=settings.applicationinsights_connection_string,
        credential=DefaultAzureCredential(),  # la identidad del equipo tiene Monitoring Metrics Publisher: sin la llave
        logger_name="agent",  # solo los logs del agente (la trayectoria de cada turno), no los de cada librería
    )
    log.info("Telemetría: App Insights del equipo")
    return True


def _mcp_hint(mcp: McpSettings) -> str:
    """Qué revisar cuando el MCP no responde. El cliente MCP no expone el código HTTP: se deduce de la configuración."""
    if urlparse(mcp.url).hostname in ("127.0.0.1", "localhost"):
        return f"No hay un MCP en {mcp.url}. Levanta el mock (uv run python dev/mcp/mock_mcp.py) o deja MCP_URL vacío."
    if not mcp.scope:
        return f"El MCP en {mcp.url} no respondió: falta MCP_SCOPE en el .env (el compartido pide un token de Entra)."
    return f"El MCP en {mcp.url} no respondió o rechazó tu token: revisa MCP_URL, MCP_SCOPE y que hiciste az login."


def build_judge(settings: Settings, kind: JudgeKind | None = None) -> Judge:
    foundry = settings.foundry
    match kind or settings.judge:
        case JudgeKind.LOCAL:
            return GEvalJudge(build_chat_model(foundry, foundry.judge_deployment))
        case JudgeKind.AZURE_EVALUATION:
            _require_endpoint(foundry)
            credential = build_credential(foundry.auth_provider, foundry.api_key)
            return DecisionJudge(foundry.endpoint, credential, foundry.decision_deployment, foundry.timeout_s)
        case JudgeKind.PANEL:  # S11: los mismos dos jueces de S5, cada uno armado por su propia rama
            return PanelJudge(build_judge(settings, JudgeKind.AZURE_EVALUATION), build_judge(settings, JudgeKind.LOCAL))


def build_guardrail(settings: Settings) -> Guardrail | None:
    """S12: según GUARDRAILS. decision-1 con el umbral calibrado (GUARD_THRESHOLD); off, ninguno."""
    log.info("Guardrails: %s", settings.guardrails)
    if settings.guardrails is GuardrailKind.OFF:
        return None
    foundry = settings.foundry
    _require_endpoint(foundry)
    client = DecisionClient(foundry.endpoint, build_credential(foundry.auth_provider, foundry.api_key), foundry.timeout_s)
    return DecisionGuardrail(client, foundry.decision_deployment, settings.guard_threshold)


def build_runtime(settings: Settings) -> AgentRuntime | None:
    """Quién conduce el turno, según AGENT_RUNTIME. None: el ciclo ReAct propio, que ChatService arma sobre el modelo."""
    log.info("Agent runtime: %s", settings.agent_runtime)
    if settings.agent_runtime is AgentRuntimeKind.REACT:
        return None
    foundry = settings.foundry
    _require_endpoint(foundry)
    return AgentFrameworkRuntime(
        endpoint=foundry.endpoint,
        credential=build_credential(foundry.auth_provider, foundry.api_key),
        deployment=foundry.deployment,
        timeout_s=foundry.timeout_s,
        max_retries=foundry.max_retries,
    )


def build_chat_service(
    settings: Settings,
    chat_model: FoundryChatModel | None = None,  # en los tests, un fake con complete y rewrite
    embedder: Embedder | None = None,
    knowledge_base: KnowledgeBase | None = None,
    tools: Tools | None = None,  # en los tests, un fake
    guardrail: Guardrail | None = None,  # en los tests, un fake; si no, según GUARDRAILS
) -> ChatService:
    """El agente completo. Lo usan la API y la evaluación (uv run eval): se evalúa exactamente lo que se despliega."""
    model = chat_model or build_chat_model(settings.foundry)
    if guardrail is None and chat_model is None:  # con un modelo inyectado (tests), solo el guardrail que se pase
        guardrail = build_guardrail(settings)
    return ChatService(
        model=model,
        rewriter=model,  # el mismo modelo de chat reescribe las preguntas de seguimiento
        embedder=embedder or build_embedder(settings.foundry),
        knowledge_base=knowledge_base or build_ready_knowledge_base(settings),
        store=InMemoryConversationStore() if chat_model else build_store(settings.cosmos),  # tests: nunca Cosmos
        system_prompt=load_prompt(settings.domain),
        max_turns=settings.max_turns,
        top_k=settings.search.top_k,
        tools=tools or build_tools(settings.mcp, settings.domain),
        skill=load_skill(settings.domain),
        runtime=None if chat_model else build_runtime(settings),  # con un modelo inyectado (tests), siempre ReAct
        guardrail=guardrail,
    )


def create_app(
    chat_model: FoundryChatModel | None = None,
    settings: Settings | None = None,
    embedder: Embedder | None = None,
    knowledge_base: KnowledgeBase | None = None,
    tools: Tools | None = None,
    guardrail: Guardrail | None = None,
    claims_backend: ClaimsBackend | None = None,  # en los tests, en memoria
    claims_model: StructuredModel | None = None,  # en los tests, un fake con parse
) -> FastAPI:
    settings = settings or Settings()
    testing = chat_model is not None
    if not testing:  # tests: nunca telemetría
        configure_telemetry(settings)
    # se arman una vez y los comparten el chat del cliente, el análisis de reclamos y el asistente del analista
    embedder = embedder or build_embedder(settings.foundry)
    knowledge_base = knowledge_base or build_ready_knowledge_base(settings)
    tools = tools or build_tools(settings.mcp, settings.domain)
    if guardrail is None and not testing:
        guardrail = build_guardrail(settings)
    chat_service = build_chat_service(settings, chat_model, embedder, knowledge_base, tools, guardrail)
    app = FastAPI(title=f"agent-{settings.domain}")
    app.include_router(build_router(chat_service))
    app.include_router(build_knowledge_router(knowledge_base, embedder))
    if settings.claims.enabled and has_tariff(settings.domain):
        app.include_router(_claims_router(settings, chat_model, embedder, knowledge_base, tools, guardrail,
                                          claims_backend, claims_model))
    app.add_exception_handler(AgentError, agent_error_handler)
    return app


def _claims_router(
    settings: Settings, chat_model: FoundryChatModel | None, embedder: Embedder, knowledge_base: KnowledgeBase,
    tools: Tools | None, guardrail: Guardrail | None, backend: ClaimsBackend | None, claims_model: StructuredModel | None,
):
    testing = chat_model is not None
    backend = backend or build_claims_backend(settings, in_memory=testing)
    model = claims_model or (chat_model if testing else build_chat_model(settings.foundry, settings.claims.deployment))
    processor = build_claim_processor(settings, backend, model, embedder, knowledge_base, tools, guardrail)
    chat = chat_model or build_chat_model(settings.foundry)
    # el asistente del analista: RAG y consultas al ledger. Sin tools de acción (no existen en LedgerTools) y sin el
    # guardrail del cliente, calibrado para clientes: un analista pregunta por otros clientes todo el tiempo
    analyst_chat = ChatService(
        model=chat, rewriter=chat, embedder=embedder, knowledge_base=knowledge_base,
        store=InMemoryConversationStore() if testing else build_store(settings.cosmos),
        system_prompt=claims_prompt(settings.domain, "analyst"), max_turns=settings.max_turns, top_k=settings.search.top_k,
        tools=LedgerTools(backend.ledger, backend.claims),
    )
    version = VersionResponse(version=settings.agent_version, domain=settings.domain, chat_model=settings.foundry.deployment,
                              claims_model=settings.claims.deployment)
    log.info("Reclamos: análisis con %s · versión %s", settings.claims.deployment, settings.agent_version)
    return build_claims_router(processor, backend.claims, analyst_chat, version)