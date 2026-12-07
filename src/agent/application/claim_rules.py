"""Las reglas del tarifario y de la política de devoluciones, deterministas: calculan cuánto se devuelve y por qué.

Se ejecutan antes del modelo. El modelo puede discrepar (y entonces el caso se escala), pero nunca cambia el monto.
"""

from datetime import date

from agent.domain.claims import (
    BLOCKING_FINDINGS,
    ESCALATION_FINDINGS,
    REFUND_WINDOW_DAYS,
    REFUNDABLE_FINDINGS,
    FeeConcept,
    FeeStatus,
    Finding,
    FindingKind,
    LedgerCustomer,
    LedgerFee,
    LedgerTransaction,
    Recommendation,
    RuleOutcome,
)
from agent.domain.tariff import TariffCatalog

POLICY = "fee-refund-policy.docx"
SAVINGS = "savings-accounts-fees.html"
CARDS = "credit-cards-fees.pdf"
ITF_DOC = "itf-tax.md"
CENT = 0.005  # tolerancia al comparar montos en soles

ACCOUNT_CONCEPTS = {
    FeeConcept.ACCOUNT_MAINTENANCE, FeeConcept.ATM_OTHER_BANK, FeeConcept.PROVINCE_TELLER,
    FeeConcept.ACCOUNT_PAPER_STATEMENT, FeeConcept.DEBIT_CARD_REPLACEMENT,
}
CARD_CONCEPTS = {FeeConcept.CARD_MEMBERSHIP, FeeConcept.CASH_ADVANCE, FeeConcept.CARD_PAPER_STATEMENT,
                 FeeConcept.CARD_REPLACEMENT}
PAPER_STATEMENTS = {FeeConcept.ACCOUNT_PAPER_STATEMENT, FeeConcept.CARD_PAPER_STATEMENT}
MEMBERSHIP_MONTHLY_MINIMUM = {"Clásica": 400.0, "Oro": 800.0}
MEMBERSHIP_ANNUAL_MINIMUM = {"Platinum": 25_000.0}
PREMIUM_MIN_BALANCE = 10_000.0
SUELDO_FREE_ATM_PER_MONTH = 2
THEFT_REASONS = {"robo", "fraude"}


def product_for(concept: FeeConcept, customer: LedgerCustomer) -> str | None:
    if concept in ACCOUNT_CONCEPTS:
        return customer.account_product.value
    if concept in CARD_CONCEPTS:
        return customer.card_product.value if customer.card_product else None
    return None


def check_fee(
    fee: LedgerFee,
    customer: LedgerCustomer,
    fees: list[LedgerFee],
    transactions: list[LedgerTransaction],
    claim_date: date,
    catalog: TariffCatalog,
) -> RuleOutcome:
    """Todas las reglas sobre un cobro. Los hallazgos explican; la recomendación sale de su combinación."""
    findings: list[Finding] = []
    if fee.status is FeeStatus.REFUNDED:
        findings.append(Finding(kind=FindingKind.ALREADY_REFUNDED, source=POLICY,
                                detail=f"El cobro ya fue devuelto (S/ {fee.refunded_amount:.2f})."))
    age = (claim_date - fee.date).days
    if age > REFUND_WINDOW_DAYS:
        findings.append(Finding(kind=FindingKind.OUT_OF_WINDOW, source=POLICY,
                                detail=f"El cobro es del {fee.date:%d/%m/%Y}: {age} días antes del reclamo; la política "
                                "admite devoluciones de cobros de hasta 1 año."))

    entry = catalog.lookup(fee.concept, product_for(fee.concept, customer), fee.date)
    expected = entry.expected_for(fee.operation_amount) if entry else None
    if fee.concept is FeeConcept.ITF:
        findings.extend(_itf(fee, transactions))
    elif entry is None or expected is None:
        findings.append(Finding(kind=FindingKind.UNKNOWN_TARIFF,
                                detail=f"No hay una tarifa de '{fee.description}' vigente el {fee.date:%d/%m/%Y} para "
                                "este producto: requiere revisión manual."))
    else:
        findings.extend(_duplicate(fee, fees))
        findings.extend(_exemptions(fee, customer, transactions, fees))
        if fee.amount > expected + CENT:
            findings.append(Finding(
                kind=FindingKind.TARIFF_MISMATCH, source=entry.source, refundable_amount=round(fee.amount - expected, 2),
                detail=f"Se cobró S/ {fee.amount:.2f}; el tarifario vigente el {fee.date:%d/%m/%Y} ({entry.source}) "
                f"fija S/ {expected:.2f}.",
            ))
        if fee.concept in PAPER_STATEMENTS and not customer.paper_statement_opt_in:
            findings.append(Finding(kind=FindingKind.NOT_REQUESTED, source=POLICY, refundable_amount=fee.amount,
                                    detail="El cliente no pidió el estado de cuenta físico: es un servicio no solicitado."))

    if not any(finding.kind in REFUNDABLE_FINDINGS | BLOCKING_FINDINGS | ESCALATION_FINDINGS
               | {FindingKind.NOT_A_BANK_FEE} for finding in findings):
        source = entry.source if entry else None
        amount = f"S/ {expected:.2f}" if expected is not None else "el monto del tarifario"
        findings.append(Finding(kind=FindingKind.CORRECT_CHARGE, source=source,
                                detail=f"El cobro de S/ {fee.amount:.2f} corresponde al tarifario vigente ({amount})."))
    return _combine(fee, findings, expected)


def _combine(fee: LedgerFee, findings: list[Finding], expected: float | None) -> RuleOutcome:
    kinds = {finding.kind for finding in findings}
    if kinds & BLOCKING_FINDINGS:
        return RuleOutcome(recommendation=Recommendation.REJECT, refund_amount=0.0, findings=findings,
                           expected_amount=expected)
    if kinds & ESCALATION_FINDINGS:
        return RuleOutcome(recommendation=Recommendation.ESCALATE, refund_amount=0.0, findings=findings,
                           expected_amount=expected)
    refundable = [finding.refundable_amount for finding in findings if finding.kind in REFUNDABLE_FINDINGS]
    if refundable:
        # no se suman: un cobro duplicado y además mal tarifado no se devuelve dos veces. Nunca más de lo cobrado
        amount = round(min(max(refundable), fee.amount - fee.refunded_amount), 2)
        return RuleOutcome(recommendation=Recommendation.APPROVE, refund_amount=amount, findings=findings,
                           expected_amount=expected)
    return RuleOutcome(recommendation=Recommendation.REJECT, refund_amount=0.0, findings=findings, expected_amount=expected)


def _duplicate(fee: LedgerFee, fees: list[LedgerFee]) -> list[Finding]:
    """La misma comisión, el mismo día, por el mismo monto y la misma operación (o sin operación, en el mismo día)."""
    twins = [
        other for other in fees
        if other.id != fee.id and other.concept == fee.concept and other.date == fee.date
        and abs(other.amount - fee.amount) <= CENT and other.operation_id == fee.operation_id
        and other.status is FeeStatus.CHARGED
    ]
    if not twins:
        return []
    return [Finding(kind=FindingKind.DUPLICATE, source=POLICY, refundable_amount=fee.amount,
                    detail=f"Cobro duplicado: {twins[0].id} es la misma comisión por la misma operación el mismo día.")]


def _exemptions(
    fee: LedgerFee, customer: LedgerCustomer, transactions: list[LedgerTransaction], fees: list[LedgerFee]
) -> list[Finding]:
    match fee.concept:
        case FeeConcept.ACCOUNT_MAINTENANCE if customer.account_product.value == "Cuenta Premium":
            period = fee.period or f"{fee.date:%Y-%m}"
            balance = customer.monthly_avg_balance.get(period)
            if balance is not None and balance >= PREMIUM_MIN_BALANCE:
                return [Finding(kind=FindingKind.EXEMPT, source=SAVINGS, refundable_amount=fee.amount,
                                detail=f"Saldo promedio de {period}: S/ {balance:,.2f}. La Cuenta Premium exonera el "
                                "mantenimiento desde S/ 10 000.")]
        case FeeConcept.ATM_OTHER_BANK if customer.account_product.value == "Cuenta Sueldo":
            month = f"{fee.date:%Y-%m}"
            withdrawals = sorted(
                (t for t in transactions if t.kind == "atm_other_bank" and f"{t.date:%Y-%m}" == month),
                key=lambda t: (t.date, t.id),
            )
            position = next((n for n, t in enumerate(withdrawals, start=1) if t.id == fee.operation_id), None)
            if position is not None and position <= SUELDO_FREE_ATM_PER_MONTH:
                return [Finding(kind=FindingKind.EXEMPT, source=SAVINGS, refundable_amount=fee.amount,
                                detail=f"Fue el retiro n.º {position} del mes en cajeros de otros bancos: la Cuenta "
                                "Sueldo no cobra los dos primeros.")]
        case FeeConcept.CARD_MEMBERSHIP if customer.card_product is not None:
            return _membership(fee, customer)
        case FeeConcept.CARD_REPLACEMENT if fee.attributes.get("replacement_reason") in THEFT_REASONS:
            earlier = [
                other for other in fees
                if other.concept is FeeConcept.CARD_REPLACEMENT and other.id != fee.id and other.date.year == fee.date.year
                and other.date < fee.date and other.attributes.get("replacement_reason") in THEFT_REASONS
            ]
            if not earlier:
                return [Finding(kind=FindingKind.EXEMPT, source=CARDS, refundable_amount=fee.amount,
                                detail="Reposición por robo o fraude: la primera del año no tiene costo.")]
    return []


def _membership(fee: LedgerFee, customer: LedgerCustomer) -> list[Finding]:
    """La membresía se exonera por el consumo de los 12 meses anteriores al cobro."""
    months = _previous_months(fee.date, 12)
    spend = [customer.monthly_card_spend.get(month, 0.0) for month in months]
    product = customer.card_product.value if customer.card_product else ""
    if product in MEMBERSHIP_MONTHLY_MINIMUM:
        minimum = MEMBERSHIP_MONTHLY_MINIMUM[product]
        if all(value >= minimum for value in spend):
            return [Finding(kind=FindingKind.EXEMPT, source=CARDS, refundable_amount=fee.amount,
                            detail=f"Consumo mensual de los últimos 12 meses siempre desde S/ {minimum:,.0f}: la "
                            f"tarjeta {product} exonera la membresía.")]
    if product in MEMBERSHIP_ANNUAL_MINIMUM:
        minimum, total = MEMBERSHIP_ANNUAL_MINIMUM[product], sum(spend)
        if total >= minimum:
            return [Finding(kind=FindingKind.EXEMPT, source=CARDS, refundable_amount=fee.amount,
                            detail=f"Consumo de los últimos 12 meses: S/ {total:,.2f}. La tarjeta {product} exonera la "
                            f"membresía desde S/ {minimum:,.0f} al año.")]
    return []


def _itf(fee: LedgerFee, transactions: list[LedgerTransaction]) -> list[Finding]:
    operation = next((t for t in transactions if t.id == fee.operation_id), None)
    amount = abs(fee.operation_amount if fee.operation_amount is not None else (operation.amount if operation else 0))
    if operation is not None and operation.kind == "payroll_deposit":
        return [Finding(kind=FindingKind.NOT_APPLICABLE_TAX, source=ITF_DOC, refundable_amount=fee.amount,
                        detail="Se retuvo ITF a un abono de remuneraciones, que no está afecto.")]
    if amount < 1000:
        return [Finding(kind=FindingKind.NOT_APPLICABLE_TAX, source=ITF_DOC, refundable_amount=fee.amount,
                        detail=f"Se retuvo ITF a una operación de S/ {amount:,.2f}; las menores a S/ 1 000 no están afectas.")]
    return [Finding(kind=FindingKind.NOT_A_BANK_FEE, source=ITF_DOC,
                    detail=f"El ITF (0,005 %) es un impuesto que el banco solo retiene; la operación de S/ {amount:,.2f} "
                    "sí está afecta, así que no procede la devolución.")]


def _previous_months(on: date, count: int) -> list[str]:
    year, month = on.year, on.month
    months = []
    for _ in range(count):
        month -= 1
        if month == 0:
            year, month = year - 1, 12
        months.append(f"{year:04d}-{month:02d}")
    return months
