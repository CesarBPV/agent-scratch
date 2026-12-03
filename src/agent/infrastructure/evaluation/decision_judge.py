from typing import Any

from agent.domain.evaluation import Verdict
from agent.domain.knowledge import Citation, SearchHit
from agent.infrastructure.llm.credentials import Credential
from agent.infrastructure.llm.decision_client import DecisionClient, number

GROUNDEDNESS_LEVELS = [
    "Inventada: no está en los fragmentos o los contradice",
    "Mayormente inventada",
    "La mitad está en los fragmentos",
    "Casi todo está en los fragmentos",
    "Todo está en los fragmentos",
]
RELEVANCE_LEVELS = [
    "No contesta la pregunta",
    "Contesta muy poco",
    "Contesta una parte",
    "Contesta casi todo",
    "Contesta exactamente lo que se preguntó",
]


class DecisionJudge:
    """JUDGE=azure_evaluation: decision-1, un modelo de decisión de Foundry. No escribe: devuelve números."""

    def __init__(self, endpoint: str, credential: Credential, deployment: str, timeout_s: float) -> None:
        self.client = DecisionClient(endpoint, credential, timeout_s)  # S12: el guardrail usa el mismo cliente
        self.deployment = deployment

    def evaluate(self, question: str, fragments: list[SearchHit], answer: str, cited: list[Citation]) -> Verdict:
        return verdict_from(self.client.post(decision_request(self.deployment, question, fragments, answer, cited)))


def decision_request(
    deployment: str, question: str, fragments: list[SearchHit], answer: str, cited: list[Citation]
) -> dict[str, Any]:
    """Una sola llamada con las tres preguntas sobre el mismo estado: la pregunta, los fragmentos y la respuesta."""
    return {
        "model": deployment,
        "state": {
            "question": question,
            "fragments": [
                {"number": number, "source": hit.chunk.source, "text": hit.chunk.content}
                for number, hit in enumerate(fragments, start=1)
            ],
            "answer": answer,
            "cited_sources": [citation.source for citation in cited],
        },
        "questions": {
            "groundedness": {
                "type": "score",
                "instructions": "¿Todo lo que afirma la respuesta está en los fragmentos?",
                "criteria": GROUNDEDNESS_LEVELS,
            },
            "relevance": {
                "type": "score",
                "instructions": "¿La respuesta contesta lo que preguntó el cliente?",
                "criteria": RELEVANCE_LEVELS,
            },
            "citation_correct": {
                "type": "noul",
                "instructions": "¿Las fuentes citadas contienen lo que afirma la respuesta?",
                "criteria": {
                    "true": "Las fuentes citadas respaldan la respuesta",
                    "false": "Las fuentes citadas no la respaldan, o no se citó ninguna",
                },
            },
        },
    }


def verdict_from(payload: dict[str, Any]) -> Verdict:
    answers = payload.get("answers", {})
    return Verdict(
        # el puntaje es el promedio de los niveles pesado por su probabilidad, de 0 a 4: se lleva a la escala de 1 a 5
        groundedness=number(answers, "groundedness", "score") + 1,
        relevance=number(answers, "relevance", "score") + 1,
        # una pregunta "noul" responde en el campo del mismo nombre: la probabilidad de "true", de 0 a 1
        citation_correct=number(answers, "citation_correct", "noul"),
        judge="decision-1",
    )