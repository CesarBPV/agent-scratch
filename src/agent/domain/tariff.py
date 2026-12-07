"""El tarifario en forma ejecutable: cada fila del corpus convertida en un monto que las reglas pueden comparar.

El corpus (PDF, DOCX, HTML, CSV) es lo que lee el modelo y lo que cita; el catálogo es lo que usan las reglas para
calcular. Cada fila apunta al documento del que salió, así una regla siempre se puede citar.
"""

from datetime import date

from pydantic import BaseModel, ConfigDict, model_validator

from agent.domain.claims import FeeConcept


class TariffEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    concept: FeeConcept
    product: str | None = None  # None: aplica a cualquier producto
    amount: float | None = None  # monto fijo
    percent: float | None = None  # porcentaje del monto de la operación
    minimum: float | None = None  # mínimo por operación cuando es porcentaje
    min_operation_amount: float | None = None  # ITF: operaciones menores no están afectas
    currency: str = "PEN"
    valid_from: date
    valid_until: date | None = None
    source: str
    section: str = ""
    note: str = ""

    @model_validator(mode="after")
    def _has_a_price(self) -> "TariffEntry":
        if self.amount is None and self.percent is None:
            raise ValueError(f"{self.concept}: la fila necesita amount o percent")
        return self

    def in_force(self, on: date) -> bool:
        return self.valid_from <= on and (self.valid_until is None or on <= self.valid_until)

    def expected_for(self, operation_amount: float | None) -> float | None:
        """Lo que debió cobrarse. None si la fila es un porcentaje y no se conoce el monto de la operación."""
        if self.percent is None:
            return self.amount
        if operation_amount is None:
            return None
        value = abs(operation_amount) * self.percent / 100
        return round(max(value, self.minimum or 0.0), 2)


class TariffCatalog:
    """Búsqueda de la fila vigente en una fecha. Una fila de producto gana a la genérica."""

    def __init__(self, entries: list[TariffEntry]) -> None:
        self.entries = entries

    def lookup(self, concept: FeeConcept, product: str | None, on: date) -> TariffEntry | None:
        candidates = [entry for entry in self.entries if entry.concept == concept and entry.in_force(on)]
        specific = [entry for entry in candidates if product is not None and entry.product == product]
        generic = [entry for entry in candidates if entry.product is None]
        return (specific or generic or [None])[0]
