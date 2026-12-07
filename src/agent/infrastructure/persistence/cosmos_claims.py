"""Reclamos, ledger sintético y evaluaciones en el contenedor del equipo (team-NN, partición /userId).

No se pueden crear contenedores nuevos (la cuenta es compartida y solo hay acceso a datos), así que todo convive en el
mismo contenedor que las sesiones del chat. Cada documento lleva `type` y una partición que agrupa lo que se lee junto:

| type               | userId (partición)     | id               |
|--------------------|------------------------|------------------|
| claim              | claims                 | CLM-…            |
| case_event         | events:<claim_id>      | evt-…            |
| ledger_customer    | ledger:<customer_id>   | CUS-…            |
| ledger_fee         | ledger:<customer_id>   | FEE-…            |
| ledger_transaction | ledger:<customer_id>   | TRX-…            |
| eval_run           | evals                  | run-…            |
| eval_result        | eval:<run_id>          | <run>-<case>     |
| config             | config                 | eval-schedule    |

Las sesiones del chat usan un UUID como partición: no chocan con ninguna de estas.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from azure.core import MatchConditions
from azure.cosmos import ContainerProxy
from azure.cosmos.exceptions import CosmosAccessConditionFailedError, CosmosHttpResponseError, CosmosResourceNotFoundError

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
)
from agent.domain.errors import AgentError, ErrorKind

CLAIMS = "claims"
EVALS = "evals"
CONFIG = "config"
SCHEDULE_ID = "eval-schedule"
SYSTEM_FIELDS = ("_rid", "_self", "_etag", "_attachments", "_ts", "userId", "type")


def ledger_partition(customer_id: str) -> str:
    return f"ledger:{customer_id}"


class CosmosClaimRepository:
    # ponytail: todos los reclamos en una partición lógica (hasta 20 GB): lecturas puntuales y consultas baratas. Con
    # volumen real, particionar por cliente o por mes y leer la bandeja con una consulta entre particiones
    def __init__(self, container: ContainerProxy) -> None:
        self.container = container

    def get(self, claim_id: str) -> Claim | None:
        with _cosmos_errors():
            try:
                return _claim(self.container.read_item(item=claim_id, partition_key=CLAIMS))
            except CosmosResourceNotFoundError:
                return None

    def find(self, statuses: set[ClaimStatus] | None = None, customer_id: str | None = None, limit: int = 500) -> list[Claim]:
        query = "SELECT * FROM c WHERE c.type = 'claim'"
        parameters: list[dict[str, Any]] = []
        if statuses:
            query += " AND ARRAY_CONTAINS(@statuses, c.status)"
            parameters.append({"name": "@statuses", "value": sorted(status.value for status in statuses)})
        if customer_id:
            query += " AND c.customer_id = @customer"
            parameters.append({"name": "@customer", "value": customer_id})
        query += " ORDER BY c.created_at DESC OFFSET 0 LIMIT @limit"
        parameters.append({"name": "@limit", "value": limit})
        with _cosmos_errors():
            items = self.container.query_items(query, parameters=parameters, partition_key=CLAIMS)
            return [_claim(item) for item in items]

    def create(self, claim: Claim) -> Claim:
        with _cosmos_errors():
            created = self.container.create_item(body=_document(claim, "claim", CLAIMS))
            return _claim(created)

    def save(self, claim: Claim) -> Claim:
        body = _document(claim, "claim", CLAIMS)
        with _cosmos_errors():
            try:
                if claim.etag:
                    saved = self.container.replace_item(item=claim.id, body=body, etag=claim.etag,
                                                        match_condition=MatchConditions.IfNotModified)
                else:
                    saved = self.container.replace_item(item=claim.id, body=body)
            except CosmosAccessConditionFailedError:
                raise AgentError(ErrorKind.CONFLICT, f"el reclamo {claim.id} cambió mientras se procesaba") from None
            except CosmosResourceNotFoundError:
                raise AgentError(ErrorKind.NOT_FOUND, f"no existe el reclamo {claim.id}") from None
            return _claim(saved)

    def add_events(self, events: list[CaseEvent]) -> None:
        with _cosmos_errors():
            for event in events:
                self.container.upsert_item(body=_document(event, "case_event", f"events:{event.claim_id}"))

    def events(self, claim_id: str) -> list[CaseEvent]:
        with _cosmos_errors():
            items = self.container.query_items(
                "SELECT * FROM c WHERE c.type = 'case_event' ORDER BY c.at ASC", partition_key=f"events:{claim_id}"
            )
            return [CaseEvent.model_validate(_clean(item)) for item in items]


class CosmosFeeLedger:
    def __init__(self, container: ContainerProxy) -> None:
        self.container = container

    def customers(self) -> list[LedgerCustomer]:
        with _cosmos_errors():
            items = self.container.query_items("SELECT * FROM c WHERE c.type = 'ledger_customer'",
                                               enable_cross_partition_query=True)
            return sorted((LedgerCustomer.model_validate(_clean(item)) for item in items), key=lambda customer: customer.id)

    def customer(self, customer_id: str) -> LedgerCustomer | None:
        with _cosmos_errors():
            try:
                item = self.container.read_item(item=customer_id, partition_key=ledger_partition(customer_id))
            except CosmosResourceNotFoundError:
                return None
            return LedgerCustomer.model_validate(_clean(item))

    def fees(self, customer_id: str) -> list[LedgerFee]:
        return [LedgerFee.model_validate(item) for item in self._of_type(customer_id, "ledger_fee")]

    def fee(self, customer_id: str, fee_id: str) -> LedgerFee | None:
        with _cosmos_errors():
            try:
                item = self.container.read_item(item=fee_id, partition_key=ledger_partition(customer_id))
            except CosmosResourceNotFoundError:
                return None
            return LedgerFee.model_validate(_clean(item)) if item.get("type") == "ledger_fee" else None

    def transactions(self, customer_id: str) -> list[LedgerTransaction]:
        return [LedgerTransaction.model_validate(item) for item in self._of_type(customer_id, "ledger_transaction")]

    def save_fee(self, fee: LedgerFee) -> None:
        with _cosmos_errors():
            self.container.upsert_item(body=_document(fee, "ledger_fee", ledger_partition(fee.customer_id)))

    def save_customer(self, customer: LedgerCustomer) -> None:
        with _cosmos_errors():
            self.container.upsert_item(body=_document(customer, "ledger_customer", ledger_partition(customer.id)))

    def save_transaction(self, transaction: LedgerTransaction) -> None:
        with _cosmos_errors():
            self.container.upsert_item(body=_document(transaction, "ledger_transaction",
                                                      ledger_partition(transaction.customer_id)))

    def _of_type(self, customer_id: str, kind: str) -> list[dict[str, Any]]:
        with _cosmos_errors():
            items = self.container.query_items(
                "SELECT * FROM c WHERE c.type = @type ORDER BY c.date DESC",
                parameters=[{"name": "@type", "value": kind}], partition_key=ledger_partition(customer_id),
            )
            return [_clean(item) for item in items]


class CosmosEvalStore:
    def __init__(self, container: ContainerProxy) -> None:
        self.container = container

    def save_run(self, run: EvalRun) -> None:
        with _cosmos_errors():
            self.container.upsert_item(body=_document(run, "eval_run", EVALS))

    def get_run(self, run_id: str) -> EvalRun | None:
        with _cosmos_errors():
            try:
                return EvalRun.model_validate(_clean(self.container.read_item(item=run_id, partition_key=EVALS)))
            except CosmosResourceNotFoundError:
                return None

    def runs(self, limit: int = 50) -> list[EvalRun]:
        with _cosmos_errors():
            items = self.container.query_items(
                "SELECT * FROM c WHERE c.type = 'eval_run' ORDER BY c.created_at DESC OFFSET 0 LIMIT @limit",
                parameters=[{"name": "@limit", "value": limit}], partition_key=EVALS,
            )
            return [EvalRun.model_validate(_clean(item)) for item in items]

    def save_results(self, results: list[EvalCaseResult]) -> None:
        with _cosmos_errors():
            for result in results:
                self.container.upsert_item(body=_document(result, "eval_result", f"eval:{result.run_id}"))

    def results(self, run_id: str) -> list[EvalCaseResult]:
        with _cosmos_errors():
            items = self.container.query_items("SELECT * FROM c WHERE c.type = 'eval_result'", partition_key=f"eval:{run_id}")
            return sorted((EvalCaseResult.model_validate(_clean(item)) for item in items), key=lambda result: result.case_id)

    def schedule(self) -> EvalSchedule:
        with _cosmos_errors():
            try:
                item = self.container.read_item(item=SCHEDULE_ID, partition_key=CONFIG)
            except CosmosResourceNotFoundError:
                return EvalSchedule()
            return EvalSchedule.model_validate({**_clean(item), "etag": item.get("_etag")})

    def save_schedule(self, schedule: EvalSchedule) -> EvalSchedule:
        body = {**schedule.model_dump(mode="json"), "id": SCHEDULE_ID, "userId": CONFIG, "type": "config"}
        with _cosmos_errors():
            try:
                if schedule.etag:
                    saved = self.container.replace_item(item=SCHEDULE_ID, body=body, etag=schedule.etag,
                                                        match_condition=MatchConditions.IfNotModified)
                else:
                    saved = self.container.upsert_item(body=body)
            except CosmosAccessConditionFailedError:
                raise AgentError(ErrorKind.CONFLICT, "el horario cambió mientras se guardaba") from None
            return EvalSchedule.model_validate({**_clean(saved), "etag": saved.get("_etag")})


def _document(model: Any, kind: str, partition: str) -> dict[str, Any]:
    return {**model.model_dump(mode="json"), "userId": partition, "type": kind}


def _clean(item: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in item.items() if key not in SYSTEM_FIELDS}


def _claim(item: dict[str, Any]) -> Claim:
    return Claim.model_validate({**_clean(item), "etag": item.get("_etag")})


@contextmanager
def _cosmos_errors() -> Iterator[None]:
    try:
        yield
    except CosmosHttpResponseError as error:
        if error.status_code == 409:
            raise AgentError(ErrorKind.CONFLICT, "el documento ya existe en Cosmos DB") from error
        if error.status_code == 429:
            raise AgentError(ErrorKind.RATE_LIMIT, "Cosmos DB está limitando las peticiones (429)") from error
        raise AgentError(ErrorKind.UPSTREAM, f"error de Cosmos DB: HTTP {error.status_code}") from error
