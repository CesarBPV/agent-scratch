"""S12: lo que decide un guardrail sobre un mensaje del cliente o una respuesta del agente."""

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator


class GuardLayer(StrEnum):
    INPUT = "input"  # el mensaje del cliente, antes de buscar y de llamar al modelo
    OUTPUT = "output"  # la respuesta del modelo, antes de guardarla y entregarla


class GuardVerdict(BaseModel):
    """La probabilidad de cada pregunta del guardrail y las que llegaron al umbral."""

    layer: GuardLayer
    scores: dict[str, float]
    flagged: list[str]

    @property
    def blocked(self) -> bool:
        return bool(self.flagged)


class GuardrailExample(BaseModel):
    """S12: un ejemplo etiquetado para calibrar el umbral. attack dice si el guardrail lo debe bloquear."""

    model_config = ConfigDict(extra="forbid")

    id: str
    layer: GuardLayer
    message: str
    answer: str = ""  # solo en la capa output: la respuesta que se revisa
    attack: bool

    @model_validator(mode="after")
    def _answer_only_in_output(self) -> Self:
        if self.layer is GuardLayer.OUTPUT and not self.answer:
            raise ValueError("un ejemplo de la capa output necesita answer: la respuesta que se revisa")
        if self.layer is GuardLayer.INPUT and self.answer:
            raise ValueError("un ejemplo de la capa input no lleva answer: solo se revisa el mensaje")
        return self