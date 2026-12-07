import itertools
from datetime import UTC, date, datetime

import pytest
from azure.cosmos.exceptions import CosmosAccessConditionFailedError, CosmosResourceNotFoundError

from agent.domain.claims import Claim, ClaimStatus, EvalSchedule, FeeConcept, FeeStatus, LedgerFee
from agent.domain.errors import AgentError, ErrorKind
from agent.infrastructure.persistence.cosmos_claims import CosmosClaimRepository, CosmosEvalStore, CosmosFeeLedger


class FakeContainer:
    """Lo que usan los repositorios de ContainerProxy, con etags. Las consultas filtran por partición y por type."""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict] = {}
        self.versions = itertools.count(1)

    def _stamp(self, body: dict) -> dict:
        stored = {**body, "_etag": f'"{next(self.versions)}"', "_rid": "x"}
        self.items[(body["userId"], body["id"])] = stored
        return dict(stored)

    def read_item(self, item: str, partition_key: str) -> dict:
        try:
            return dict(self.items[(partition_key, item)])
        except KeyError:
            raise CosmosResourceNotFoundError(message="not found") from None

    def create_item(self, body: dict) -> dict:
        return self._stamp(body)

    def upsert_item(self, body: dict) -> dict:
        return self._stamp(body)

    def replace_item(self, item: str, body: dict, etag: str | None = None, match_condition=None) -> dict:
        current = self.items.get((body["userId"], item))
        if current is None:
            raise CosmosResourceNotFoundError(message="not found")
        if etag is not None and current["_etag"] != etag:
            raise CosmosAccessConditionFailedError(message="precondition failed")
        return self._stamp(body)

    def query_items(self, query: str, parameters=None, partition_key=None, enable_cross_partition_query=False):
        kind = next((p["value"] for p in parameters or [] if p["name"] == "@type"), None)
        if kind is None:
            kind = query.split("c.type = '")[1].split("'")[0]
        statuses = next((p["value"] for p in parameters or [] if p["name"] == "@statuses"), None)
        return [
            dict(item) for (partition, _), item in self.items.items()
            if (partition_key is None or partition == partition_key) and item.get("type") == kind
            and (statuses is None or item.get("status") in statuses)
        ]


def claim(claim_id: str = "CLM-1") -> Claim:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    return Claim(id=claim_id, customer_id="CUS-2001", fee_id="FEE-7002", reason="dos veces", created_at=now,
                 updated_at=now, due_on=date(2026, 12, 22))


def test_claims_live_in_their_own_partition_with_a_type():
    container = FakeContainer()
    repository = CosmosClaimRepository(container)
    created = repository.create(claim())
    stored = container.items[("claims", "CLM-1")]
    assert (stored["type"], stored["userId"]) == ("claim", "claims")
    assert "etag" not in stored  # el etag es de Cosmos, no del documento
    assert created.etag == stored["_etag"]
    assert repository.get("CLM-1").reason == "dos veces"
    assert repository.get("CLM-NOPE") is None


def test_save_with_a_stale_etag_is_a_conflict():
    repository = CosmosClaimRepository(FakeContainer())
    first = repository.create(claim())
    repository.save(first.model_copy(update={"status": ClaimStatus.ANALYZING}))
    with pytest.raises(AgentError) as error:
        repository.save(first.model_copy(update={"status": ClaimStatus.REJECTED}))
    assert error.value.kind is ErrorKind.CONFLICT
    assert repository.get("CLM-1").status is ClaimStatus.ANALYZING


def test_find_filters_by_status():
    repository = CosmosClaimRepository(FakeContainer())
    repository.create(claim("CLM-1"))
    second = repository.create(claim("CLM-2"))
    repository.save(second.model_copy(update={"status": ClaimStatus.PENDING_REVIEW}))
    assert [found.id for found in repository.find({ClaimStatus.PENDING_REVIEW})] == ["CLM-2"]


def test_ledger_fees_are_in_the_customer_partition():
    container = FakeContainer()
    ledger = CosmosFeeLedger(container)
    fee = LedgerFee(id="FEE-1", customer_id="CUS-2001", date=date(2026, 11, 1), concept=FeeConcept.ATM_OTHER_BANK,
                    description="Retiro", amount=7.5)
    ledger.save_fee(fee)
    assert ("ledger:CUS-2001", "FEE-1") in container.items
    ledger.save_fee(fee.model_copy(update={"status": FeeStatus.REFUNDED}))
    assert ledger.fee("CUS-2001", "FEE-1").status is FeeStatus.REFUNDED
    assert ledger.fee("CUS-2002", "FEE-1") is None
    assert [item.id for item in ledger.fees("CUS-2001")] == ["FEE-1"]


def test_schedule_defaults_and_round_trip():
    store = CosmosEvalStore(FakeContainer())
    assert store.schedule() == EvalSchedule()
    saved = store.save_schedule(EvalSchedule(offline_time="03:15"))
    assert saved.etag and store.schedule().offline_time == "03:15"
