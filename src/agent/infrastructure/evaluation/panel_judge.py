from statistics import mean

from agent.domain.evaluation import MIN_SCORE, Verdict, passes
from agent.domain.knowledge import Citation, SearchHit
from agent.domain.ports import Judge


class PanelJudge:
    """JUDGE=panel (S11): revisión de pares entre modelos. Dos jueces distintos califican la misma respuesta por separado.

    Si coinciden en aprobar o reprobar, ese es el veredicto; si no, el turno queda en disputa y cuenta como falla:
    un despliegue no se aprueba con la duda de uno de los jueces.
    """

    def __init__(self, first: Judge, second: Judge, min_score: float = MIN_SCORE) -> None:
        self.first = first
        self.second = second
        self.min_score = min_score

    def evaluate(self, question: str, fragments: list[SearchHit], answer: str, cited: list[Citation]) -> Verdict:
        verdicts = [judge.evaluate(question, fragments, answer, cited) for judge in (self.first, self.second)]
        return Verdict(
            groundedness=mean(verdict.groundedness for verdict in verdicts),
            relevance=mean(verdict.relevance for verdict in verdicts),
            citation_correct=mean(verdict.citation_correct for verdict in verdicts),
            reasoning=next((verdict.reasoning for verdict in verdicts if verdict.reasoning), ""),
            judge="panel",
            agreement=len({passes(verdict, self.min_score) for verdict in verdicts}) == 1,
            verdicts=verdicts,
        )