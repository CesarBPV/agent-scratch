"""Lo que comparten el worker y el backoffice locales: Cosmos, las colas, el cliente del agente y el evaluador."""

import logging
from dataclasses import dataclass
from pathlib import Path

from agent.application.claim_evaluation import ClaimEvaluator
from agent.application.claim_service import ClaimWorkflow
from agent.domain.claims import LabeledClaim
from agent.domain.ports import Judge, WorkQueue
from agent.infrastructure.bootstrap import ClaimsBackend, build_claims_backend, build_judge
from agent.infrastructure.config.settings import ROOT, OpsSettings, Settings
from agent.infrastructure.ops.agent_client import AgentClient
from agent.infrastructure.ops.queue import StorageWorkQueue

log = logging.getLogger(__name__)


@dataclass
class OpsServices:
    settings: Settings
    ops: OpsSettings
    backend: ClaimsBackend
    workflow: ClaimWorkflow
    claims_queue: WorkQueue
    eval_queue: WorkQueue
    agent: AgentClient
    evaluator: ClaimEvaluator


def load_labels(domain: str, root: Path = ROOT) -> list[LabeledClaim]:
    path = root / "evals" / "claims" / f"{domain}.jsonl"
    if not path.is_file():
        return []
    return [LabeledClaim.model_validate_json(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def build_services(settings: Settings | None = None, ops: OpsSettings | None = None, judge: Judge | None = None,
                   with_judge: bool = False) -> OpsServices:
    settings = settings or Settings()
    ops = ops or OpsSettings()
    backend = build_claims_backend(settings)
    if not settings.cosmos.endpoint:
        log.warning("Sin COSMOS_ENDPOINT: el worker y el backoffice usan memoria y no ven lo que hace el agente. "
                    "Configura COSMOS_* en el .env.")
    connection = ops.queue_connection_string.get_secret_value()
    agent = AgentClient(ops.agent_url, ops.agent_scope, ops.agent_timeout_s)
    if judge is None and with_judge:
        judge = build_judge(settings)  # el juez de la evaluación online corre local, con tu az login

    def agent_info() -> dict[str, str]:
        version = agent.version()
        return {"url": ops.agent_url, "version": version.get("version", ""), "claims_model": version.get("claims_model", "")}

    evaluator = ClaimEvaluator(
        store=backend.evals, claims=backend.claims, labels=load_labels(settings.domain),
        assess=lambda case: agent.assess(case.customer_id, case.fee_id, case.reason, case.claim_date),
        judge=judge, agent_info=agent_info, concurrency=ops.eval_concurrency,
    )
    return OpsServices(
        settings=settings, ops=ops, backend=backend, workflow=ClaimWorkflow(backend.claims, backend.ledger),
        claims_queue=StorageWorkQueue(connection, ops.claims_queue), eval_queue=StorageWorkQueue(connection, ops.eval_queue),
        agent=agent, evaluator=evaluator,
    )
