"""Reclamos, ledger y evaluaciones en memoria: los tests y el desarrollo sin Cosmos. Mismo contrato que los de Cosmos."""

import threading
from itertools import count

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


class InMemoryClaimRepository:
    # ponytail: se pierde al reiniciar y cada proceso tiene la suya; el worker y la API comparten solo con Cosmos
    def __init__(self) -> None:
        self._claims: dict[str, Claim] = {}
        self._events: dict[str, list[CaseEvent]] = {}
        self._versions = count(1)
        self._lock = threading.Lock()

    def get(self, claim_id: str) -> Claim | None:
        claim = self._claims.get(claim_id)
        return claim.model_copy() if claim else None

    def find(self, statuses: set[ClaimStatus] | None = None, customer_id: str | None = None, limit: int = 500) -> list[Claim]:
        found = [
            claim.model_copy() for claim in self._claims.values()
            if (statuses is None or claim.status in statuses) and (customer_id is None or claim.customer_id == customer_id)
        ]
        return sorted(found, key=lambda claim: claim.created_at, reverse=True)[:limit]

    def create(self, claim: Claim) -> Claim:
        with self._lock:
            if claim.id in self._claims:
                raise AgentError(ErrorKind.CONFLICT, f"ya existe el reclamo {claim.id}")
            stored = claim.model_copy(update={"etag": str(next(self._versions))})
            self._claims[claim.id] = stored
            return stored.model_copy()

    def save(self, claim: Claim) -> Claim:
        with self._lock:
            current = self._claims.get(claim.id)
            if current is None:
                raise AgentError(ErrorKind.NOT_FOUND, f"no existe el reclamo {claim.id}")
            if claim.etag is not None and claim.etag != current.etag:
                raise AgentError(ErrorKind.CONFLICT, f"el reclamo {claim.id} cambió mientras se procesaba")
            stored = claim.model_copy(update={"etag": str(next(self._versions))})
            self._claims[claim.id] = stored
            return stored.model_copy()

    def add_events(self, events: list[CaseEvent]) -> None:
        for event in events:
            self._events.setdefault(event.claim_id, []).append(event)

    def events(self, claim_id: str) -> list[CaseEvent]:
        return sorted(self._events.get(claim_id, []), key=lambda event: event.at)


class InMemoryFeeLedger:
    def __init__(self, customers: list[LedgerCustomer], transactions: list[LedgerTransaction], fees: list[LedgerFee]) -> None:
        self._customers = {customer.id: customer for customer in customers}
        self._transactions = list(transactions)
        self._fees = {(fee.customer_id, fee.id): fee for fee in fees}

    def customers(self) -> list[LedgerCustomer]:
        return list(self._customers.values())

    def customer(self, customer_id: str) -> LedgerCustomer | None:
        return self._customers.get(customer_id)

    def fees(self, customer_id: str) -> list[LedgerFee]:
        own = [fee for (owner, _), fee in self._fees.items() if owner == customer_id]
        return sorted(own, key=lambda fee: (fee.date, fee.id), reverse=True)

    def fee(self, customer_id: str, fee_id: str) -> LedgerFee | None:
        return self._fees.get((customer_id, fee_id))

    def transactions(self, customer_id: str) -> list[LedgerTransaction]:
        return sorted((t for t in self._transactions if t.customer_id == customer_id), key=lambda t: (t.date, t.id), reverse=True)

    def save_fee(self, fee: LedgerFee) -> None:
        self._fees[(fee.customer_id, fee.id)] = fee


class InMemoryEvalStore:
    def __init__(self) -> None:
        self._runs: dict[str, EvalRun] = {}
        self._results: dict[str, dict[str, EvalCaseResult]] = {}
        self._schedule = EvalSchedule()

    def save_run(self, run: EvalRun) -> None:
        self._runs[run.id] = run

    def get_run(self, run_id: str) -> EvalRun | None:
        return self._runs.get(run_id)

    def runs(self, limit: int = 50) -> list[EvalRun]:
        return sorted(self._runs.values(), key=lambda run: run.created_at, reverse=True)[:limit]

    def save_results(self, results: list[EvalCaseResult]) -> None:
        for result in results:
            self._results.setdefault(result.run_id, {})[result.id] = result

    def results(self, run_id: str) -> list[EvalCaseResult]:
        return sorted(self._results.get(run_id, {}).values(), key=lambda result: result.case_id)

    def schedule(self) -> EvalSchedule:
        return self._schedule.model_copy()

    def save_schedule(self, schedule: EvalSchedule) -> EvalSchedule:
        self._schedule = schedule.model_copy()
        return self.schedule()
