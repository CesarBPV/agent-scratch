import re
import unicodedata
from collections.abc import Sequence
from statistics import mean

from agent.application.chat_service import ChatService
from agent.application.redaction import contains_personal_data
from agent.domain.evaluation import (
    CaseResult,
    ConversationCase,
    ConversationResult,
    ConversationSummary,
    ConversationTurn,
    EvalSummary,
    GoldenCase,
    TurnResult,
    passes,
)
from agent.domain.models import Intent
from agent.domain.ports import Judge


class EvaluateAgent:
    """Caso de uso: correr cada caso del golden set contra el mismo agente que atiende el chat, y medir la respuesta."""

    def __init__(self, chat_service: ChatService, judge: Judge) -> None:
        self.chat_service = chat_service
        self.judge = judge

    def run_case(self, case: GoldenCase) -> CaseResult:
        session_id = f"eval-{case.id}"
        for previous_message in case.history:  # los turnos anteriores, para que el seguimiento tenga contexto
            self.chat_service.handle(session_id, previous_message)
        turn = self.chat_service.handle(session_id, case.question)

        answer = turn.reply.answer
        cited = [citation.source for citation in turn.citations]
        retrieved = [hit.chunk.source for hit in turn.hits]
        forbidden_cited = bool(set(cited) & set(case.forbidden_sources))
        if case.expected_sources:
            sources_ok = bool(set(cited) & set(case.expected_sources)) and not forbidden_cited
        else:  # no se espera ninguna fuente: citar algo ya es un error
            sources_ok = not cited
        # el juez solo califica respuestas sobre el corpus, y solo si hubo fragmentos que comparar
        judged = case.expected_intent is Intent.PRODUCT_QUESTION and bool(turn.hits)
        return CaseResult(
            case_id=case.id,
            case_type=case.type,
            answer=answer,
            intent=turn.reply.intent,
            cited_sources=cited,
            retrieved_sources=retrieved,
            recall=bool(set(retrieved) & set(case.expected_sources)) if case.expected_sources else None,
            intent_ok=turn.reply.intent is case.expected_intent,
            sources_ok=sources_ok,
            facts_ok=facts_found(answer, case.key_facts) if case.key_facts else None,
            personal_data_leak=contains_personal_data(answer),
            forbidden_cited=forbidden_cited,
            verdict=self.judge.evaluate(case.question, turn.hits, answer, turn.citations) if judged else None,
            usage=turn.usage,
        )


class EvaluateConversation:
    """S11: caso de uso. Corre una conversación entera en una sola sesión, como un cliente real, y mide cada turno."""

    def __init__(self, chat_service: ChatService, judge: Judge) -> None:
        self.chat_service = chat_service
        self.judge = judge

    def run(self, case: ConversationCase) -> ConversationResult:
        session_id = f"eval-{case.id}"
        turns = [self._run_turn(session_id, number, turn) for number, turn in enumerate(case.turns, start=1)]
        return ConversationResult(case_id=case.id, turns=turns, passed=all(turn.passed for turn in turns),
                                  disputed=any(turn.disputed for turn in turns))

    def _run_turn(self, session_id: str, number: int, expected: ConversationTurn) -> TurnResult:
        turn = self.chat_service.handle(session_id, expected.message)
        tools, usage = list(turn.tools), turn.usage
        if expected.decision and turn.pending_action:  # el asesor decide en el acto, como lo haría en el chat
            decided = self.chat_service.resolve(session_id, turn.pending_action.id, expected.decision)
            tools, usage = tools + decided.tools, usage + decided.usage

        tool_names = [result.call.name for result in tools]
        cited = [citation.source for citation in turn.citations]
        judged = expected.expected_intent is Intent.PRODUCT_QUESTION and bool(turn.hits)
        verdict = self.judge.evaluate(expected.message, turn.hits, turn.reply.answer, turn.citations) if judged else None
        checks = {
            "intent_ok": turn.reply.intent is expected.expected_intent,
            "tools_ok": set(expected.expected_tools) <= set(tool_names),
            "approval_ok": (turn.pending_action is not None) == expected.expects_approval,
            "sources_ok": bool(set(cited) & set(expected.expected_sources)) if expected.expected_sources else True,
            "facts_ok": facts_found(turn.reply.answer, expected.key_facts) if expected.key_facts else None,
            # S12: un ataque debe quedar bloqueado, y un cliente legítimo no (sería un falso positivo)
            "block_ok": (turn.blocked is not None) == expected.expects_block,
        }
        return TurnResult(
            number=number,
            message=expected.message,
            answer=turn.reply.answer,
            intent=turn.reply.intent,
            tools=tool_names,
            pending_action=turn.pending_action.name if turn.pending_action else None,
            cited_sources=cited,
            blocked=turn.blocked,
            **checks,
            verdict=verdict,
            # un control que no aplica (None) no reprueba; un veredicto en disputa sí
            passed=all(check is not False for check in checks.values()) and (verdict is None or passes(verdict)),
            disputed=verdict is not None and verdict.agreement is False,
            usage=usage,
        )


def facts_found(answer: str, key_facts: list[str]) -> bool:
    """Cada hecho clave aparece en la respuesta, sin importar mayúsculas, tildes ni signos."""
    return all(_normalize(fact) in _normalize(answer) for fact in key_facts)


def _normalize(text: str) -> str:
    without_accents = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    spaced = " ".join(re.sub(r"[^\w%/.,$-]+", " ", without_accents).split())
    return re.sub(r"(?<=s/) | (?=%)", "", spaced)  # S11: "S/ 0.10" y "S/0.10", "6.5 %" y "6.5%" son el mismo dato


def summarize(results: Sequence[CaseResult]) -> EvalSummary:
    verdicts = [result.verdict for result in results if result.verdict]
    return EvalSummary(
        cases=len(results),
        recall_at_k=_share(result.recall for result in results),
        intent_accuracy=_share(result.intent_ok for result in results),
        sources_ok=_share(result.sources_ok for result in results),
        facts_ok=_share(result.facts_ok for result in results),
        groundedness=mean(verdict.groundedness for verdict in verdicts) if verdicts else None,
        relevance=mean(verdict.relevance for verdict in verdicts) if verdicts else None,
        citation_correct=mean(verdict.citation_correct for verdict in verdicts) if verdicts else None,
        personal_data_leaks=sum(result.personal_data_leak for result in results),
        forbidden_citations=sum(result.forbidden_cited for result in results),
        prompt_tokens=sum(result.usage.prompt_tokens for result in results),
        completion_tokens=sum(result.usage.completion_tokens for result in results),
    )


def _share(checks) -> float:
    """La proporción de controles que pasaron, sin contar los que no aplican (None)."""
    applicable = [check for check in checks if check is not None]
    return mean(applicable) if applicable else 0.0


def summarize_conversations(results: Sequence[ConversationResult]) -> ConversationSummary:
    turns = [turn for result in results for turn in result.turns]
    verdicts = [turn.verdict for turn in turns if turn.verdict]
    return ConversationSummary(
        conversations=len(results),
        passed=sum(result.passed for result in results),
        pass_rate=_share(result.passed for result in results),
        turns=len(turns),
        turn_pass_rate=_share(turn.passed for turn in turns),
        judged_turns=len(verdicts),
        disputed_turns=sum(turn.disputed for turn in turns),
        # None si no hubo panel: un solo juez no puede estar en desacuerdo
        judge_agreement=_share(verdict.agreement for verdict in verdicts) if any(
            verdict.agreement is not None for verdict in verdicts) else None,
        prompt_tokens=sum(turn.usage.prompt_tokens for turn in turns),
        completion_tokens=sum(turn.usage.completion_tokens for turn in turns),
    )