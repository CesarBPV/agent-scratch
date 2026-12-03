from agent.domain.evaluation import Verdict, passes
from agent.domain.knowledge import Chunk, SearchHit
from agent.infrastructure.evaluation.panel_judge import PanelJudge

HIT = SearchHit(chunk=Chunk(id="c1", content="Plazos: 60 días.", doc_type="faq", section="FAQ", source="faq.md"), score=1.0)


class FixedJudge:
    def __init__(self, verdict: Verdict) -> None:
        self.verdict, self.questions = verdict, []

    def evaluate(self, question, fragments, answer, cited) -> Verdict:
        self.questions.append(question)
        return self.verdict


DECISION = Verdict(groundedness=5, relevance=4, citation_correct=1.0, judge="decision-1")
GEVAL_OK = Verdict(groundedness=4, relevance=5, citation_correct=0.5, reasoning="Todo está en el fragmento 1.", judge="g-eval")
GEVAL_BAD = Verdict(groundedness=2, relevance=4, citation_correct=0.0, reasoning="Inventa el monto.", judge="g-eval")


def test_both_judges_grade_the_same_answer_and_the_panel_averages_them():
    first, second = FixedJudge(DECISION), FixedJudge(GEVAL_OK)

    verdict = PanelJudge(first, second).evaluate("¿Plazo?", [HIT], "60 días.", [])

    assert first.questions == second.questions == ["¿Plazo?"]
    assert (verdict.groundedness, verdict.relevance, verdict.citation_correct) == (4.5, 4.5, 0.75)
    assert (verdict.judge, verdict.agreement, verdict.verdicts) == ("panel", True, [DECISION, GEVAL_OK])
    assert verdict.reasoning == "Todo está en el fragmento 1."  # decision-1 no escribe: el razonamiento es de G-Eval
    assert passes(verdict)


def test_when_the_judges_disagree_the_turn_is_disputed_and_never_passes():
    verdict = PanelJudge(FixedJudge(DECISION), FixedJudge(GEVAL_BAD)).evaluate("¿Plazo?", [HIT], "60 días.", [])

    assert verdict.agreement is False
    assert verdict.groundedness == 3.5
    assert not passes(verdict)


def test_both_judges_failing_is_an_agreement_but_does_not_pass():
    low = Verdict(groundedness=5, relevance=3, citation_correct=1.0, judge="decision-1")

    verdict = PanelJudge(FixedJudge(low), FixedJudge(GEVAL_BAD)).evaluate("¿Plazo?", [HIT], "60 días.", [])

    assert verdict.agreement is True
    assert not passes(verdict)


def test_a_single_verdict_passes_with_both_scores_at_the_threshold():
    assert passes(GEVAL_OK)
    assert not passes(GEVAL_OK, min_score=4.5)
    assert not passes(GEVAL_BAD)