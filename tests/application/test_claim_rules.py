import json
from datetime import date

import pytest
from claims_fakes import LABELS_FILE, LEDGER_FILE

from agent.application.claim_rules import check_fee
from agent.domain.claims import (
    AccountProduct,
    FeeConcept,
    FindingKind,
    LabeledClaim,
    LedgerCustomer,
    LedgerFee,
    Recommendation,
)
from agent.domain.tariff import TariffCatalog
from agent.infrastructure.bootstrap import load_ledger_file
from agent.infrastructure.tariff.loader import load_tariff

CATALOG = load_tariff("fees")
LEDGER = load_ledger_file(LEDGER_FILE)
LABELS = [LabeledClaim.model_validate_json(line) for line in LABELS_FILE.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("case", [case for case in LABELS if "llm" not in case.tags], ids=lambda case: case.id)
def test_rules_match_every_labeled_claim(case: LabeledClaim):
    """Las etiquetas del set y las reglas no se separan: si cambia el tarifario, este test lo dice."""
    fees = LEDGER.fees(case.customer_id)
    fee = LEDGER.fee(case.customer_id, case.fee_id)
    outcome = check_fee(fee, LEDGER.customer(case.customer_id), fees, LEDGER.transactions(case.customer_id),
                        case.claim_date, CATALOG)
    assert outcome.recommendation == case.expected_recommendation
    assert outcome.refund_amount == pytest.approx(case.expected_amount)
    assert set(case.expected_findings) <= {finding.kind for finding in outcome.findings}


def test_catalog_returns_the_tariff_in_force_on_the_charge_date():
    in_2024 = CATALOG.lookup(FeeConcept.TRANSFER_INTERBANK_IMMEDIATE, None, date(2024, 6, 1))
    in_2026 = CATALOG.lookup(FeeConcept.TRANSFER_INTERBANK_IMMEDIATE, None, date(2026, 6, 1))
    assert (in_2024.amount, in_2024.source) == (6.5, "transfer-fees-2024.csv")
    assert (in_2026.amount, in_2026.source) == (5.0, "transfer-fees.csv")


def test_catalog_prefers_the_product_row():
    assert CATALOG.lookup(FeeConcept.ATM_OTHER_BANK, "Cuenta Premium", date(2026, 1, 1)).amount == 0
    assert CATALOG.lookup(FeeConcept.ATM_OTHER_BANK, "Cuenta Simple", date(2026, 1, 1)).amount == 7.5


def test_percentage_tariff_applies_the_minimum():
    entry = CATALOG.lookup(FeeConcept.CASH_ADVANCE, "Clásica", date(2026, 1, 1))
    assert entry.expected_for(100) == 12.0
    assert entry.expected_for(1000) == 65.0
    assert entry.expected_for(None) is None


def test_refund_never_exceeds_the_charged_amount():
    customer = LedgerCustomer(id="CUS-9", full_name="Test", document_masked="****", segment="x",
                              account_product=AccountProduct.SIMPLE, account_masked="x")
    # cobrado dos veces y además por encima del tarifario: se devuelve una vez, no la suma
    first = LedgerFee(id="F1", customer_id="CUS-9", date=date(2026, 11, 1), concept=FeeConcept.ATM_OTHER_BANK,
                      description="Retiro", amount=9.0, operation_id="T1")
    second = first.model_copy(update={"id": "F2"})
    outcome = check_fee(second, customer, [first, second], [], date(2026, 12, 1), CATALOG)
    assert outcome.recommendation is Recommendation.APPROVE
    assert outcome.refund_amount == 9.0
    assert {FindingKind.DUPLICATE, FindingKind.TARIFF_MISMATCH} <= {finding.kind for finding in outcome.findings}


def test_unknown_concept_escalates():
    customer = LedgerCustomer(id="CUS-9", full_name="Test", document_masked="****", segment="x",
                              account_product=AccountProduct.SIMPLE, account_masked="x")
    fee = LedgerFee(id="F1", customer_id="CUS-9", date=date(2026, 11, 1), concept=FeeConcept.ATM_OTHER_BANK,
                    description="Retiro", amount=7.5)
    outcome = check_fee(fee, customer, [fee], [], date(2026, 12, 1), TariffCatalog([]))
    assert outcome.recommendation is Recommendation.ESCALATE


def test_labeled_set_is_balanced_enough_to_mean_something():
    counts = {recommendation: sum(case.expected_recommendation is recommendation for case in LABELS)
              for recommendation in Recommendation}
    assert counts[Recommendation.APPROVE] >= 10 and counts[Recommendation.REJECT] >= 10
    assert counts[Recommendation.ESCALATE] >= 2
    assert len({case.id for case in LABELS}) == len(LABELS)
    ledger_raw = json.loads(LEDGER_FILE.read_text(encoding="utf-8"))
    fee_ids = {(fee["customer_id"], fee["id"]) for fee in ledger_raw["fees"]}
    assert all((case.customer_id, case.fee_id) in fee_ids for case in LABELS)
