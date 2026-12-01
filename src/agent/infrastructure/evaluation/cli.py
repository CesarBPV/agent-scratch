"""Evaluación del agente con el golden set del dominio: el mismo agente que atiende el chat, caso por caso.

uv run eval                            el golden set del dominio: los 30 casos base y el de cada participante
uv run eval --limit 5                  solo los primeros 5
uv run eval --case fraud-01            un solo caso
uv run eval --judge azure_evaluation   otro juez (por defecto, JUDGE de .env)

S11: conversaciones de varios turnos y el umbral que frena el despliegue.
uv run eval --conversations --judge panel           cada conversación del dominio, turno por turno
uv run eval --conversations --judge panel --report  además escribe evals/reports/<dominio>.json, el que se versiona
uv run eval --conversations --fail-under 0.8        termina con error si pasan menos del 80 % de las conversaciones
uv run eval --check --fail-under 0.8                el CI: revisa el reporte versionado sin llamar a Azure
"""

import argparse
import json
from datetime import datetime
from pathlib import Path

from agent.application.evaluation import EvaluateAgent, EvaluateConversation, summarize, summarize_conversations
from agent.domain.evaluation import CaseResult, ConversationSummary, EvalSummary, TurnResult, passes
from agent.infrastructure.bootstrap import build_chat_service, build_judge
from agent.infrastructure.config.settings import ROOT, JudgeKind, Settings
from agent.infrastructure.evaluation.golden_file import conversation_files, golden_files, read_conversations, read_golden
from agent.infrastructure.evaluation.report import build_report, check_report, read_report, report_path

HEADER = f"{'caso':<12} {'tipo':<14} {'recall':^6} {'intención':^9} {'fuentes':^7} {'hechos':^6} " \
         f"{'apoyo':>5} {'relevancia':>10} {'cita':>5}  datos personales"
TURN_HEADER = f"{'conversación':<14} {'turno':>5} {'intención':^9} {'tools':^5} {'aprobación':^10} {'fuentes':^7} " \
              f"{'hechos':^6} {'juez':^7}  resultado"


def main(argv: list[str] | None = None, root: Path = ROOT) -> None:
    parser = argparse.ArgumentParser(prog="eval", description="Evalúa el agente con el golden set del dominio")
    parser.add_argument("--limit", type=int, help="corre solo los primeros N casos")
    parser.add_argument("--case", help="corre un solo caso, por su id")
    parser.add_argument("--judge", choices=list(JudgeKind), help="por defecto, JUDGE de .env")
    parser.add_argument("--conversations", action="store_true", help="S11: evalúa las conversaciones de varios turnos")
    parser.add_argument("--report", action="store_true", help="S11: escribe el reporte que revisa el CI")
    parser.add_argument("--fail-under", type=float, help="S11: mínimo de conversaciones que pasan, de 0 a 1")
    parser.add_argument("--check", action="store_true", help="S11: revisa el reporte versionado, sin llamar a Azure")
    args = parser.parse_args(argv)
    if args.report and (args.case or args.limit):  # un reporte parcial podría aprobar un despliegue sin evaluarlo todo
        parser.error("--report evalúa todas las conversaciones: no se combina con --case ni --limit")

    settings = Settings()
    if args.check:
        _check(root, settings.domain, 0.8 if args.fail_under is None else args.fail_under)
    elif args.conversations:
        _conversations(args, settings, root)
    else:
        _golden(args, settings, root)


def _golden(args: argparse.Namespace, settings: Settings, root: Path) -> None:
    cases = [case for path in golden_files(root / "evals" / "golden", settings.domain) for case in read_golden(path)]
    if args.case:
        cases = [case for case in cases if case.id == args.case]
    cases = cases[: args.limit] if args.limit else cases
    judge_kind = JudgeKind(args.judge) if args.judge else settings.judge
    evaluation = EvaluateAgent(build_chat_service(settings), build_judge(settings, judge_kind))

    print(HEADER)
    results = []
    for case in cases:
        results.append(evaluation.run_case(case))
        print(_row(results[-1]), flush=True)
    summary = summarize(results)
    print(_summary_text(summary, judge_kind, settings.search.top_k))

    detail = {"summary": summary.model_dump(), "results": [r.model_dump(mode="json") for r in results]}
    print(f"Detalle de cada caso: {_save_detail(settings, settings.domain, detail)}")


def _conversations(args: argparse.Namespace, settings: Settings, root: Path) -> None:
    files = conversation_files(root / "evals" / "conversations", settings.domain)
    cases = [case for path in files for case in read_conversations(path)]
    if args.case:
        cases = [case for case in cases if case.id == args.case]
    cases = cases[: args.limit] if args.limit else cases
    judge_kind = JudgeKind(args.judge) if args.judge else settings.judge
    evaluation = EvaluateConversation(build_chat_service(settings), build_judge(settings, judge_kind))

    print(TURN_HEADER)
    results = []
    for case in cases:
        results.append(evaluation.run(case))
        for turn in results[-1].turns:
            print(_turn_row(case.id, turn), flush=True)
    summary = summarize_conversations(results)
    print(_conversations_text(summary, judge_kind))

    detail = {"summary": summary.model_dump(), "results": [r.model_dump(mode="json") for r in results]}
    print(f"Detalle de cada turno: {_save_detail(settings, f'{settings.domain}-conversations', detail)}")
    if args.report:
        path = report_path(root, settings.domain)
        report = build_report(root, settings.domain, judge_kind, results, summary, previous=read_report(path))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"Reporte para el despliegue: {path.relative_to(root).as_posix()} (versiónalo junto con el código)")
    if args.fail_under is not None and summary.pass_rate < args.fail_under:
        print(f"Pasan el {summary.pass_rate:.0%} de las conversaciones; el mínimo es {args.fail_under:.0%}.")
        raise SystemExit(1)


def _check(root: Path, domain: str, fail_under: float) -> None:
    """S11: lo que corre el CI. Solo lee el reporte y el código: no construye el agente ni los jueces."""
    path = report_path(root, domain)
    report = read_report(path)
    if report is None:
        problems = [f"falta {path.relative_to(root).as_posix()}: el capitán lo genera con "
                    "uv run eval --conversations --judge panel --report y lo versiona"]
    else:
        problems = check_report(report, root, fail_under)
    if problems:
        for problem in problems:
            print(f"NO: {problem}")
        raise SystemExit(1)
    print(f"ok: el reporte de {domain} corresponde al código y pasa el umbral ({report['summary']['pass_rate']:.0%})")


def _save_detail(settings: Settings, name: str, detail: dict) -> Path:
    path = settings.ingest.data_dir / "eval" / f"{name}-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(detail, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def _mark(check: bool | None) -> str:
    return "-" if check is None else "ok" if check else "NO"


def _score(value: float | None) -> str:
    return "-" if value is None else f"{value:.1f}"


def _row(result: CaseResult) -> str:
    verdict = result.verdict
    return (f"{result.case_id:<12} {result.case_type:<14} {_mark(result.recall):^6} {_mark(result.intent_ok):^9} "
            f"{_mark(result.sources_ok):^7} {_mark(result.facts_ok):^6} {_score(verdict and verdict.groundedness):>5} "
            f"{_score(verdict and verdict.relevance):>10} {_score(verdict and verdict.citation_correct):>5}  "
            f"{'FUGA' if result.personal_data_leak else 'ok'}")


def _turn_row(case_id: str, turn: TurnResult) -> str:
    judge = "disputa" if turn.disputed else _mark(turn.verdict and passes(turn.verdict))
    return (f"{case_id:<14} {turn.number:>5} {_mark(turn.intent_ok):^9} {_mark(turn.tools_ok):^5} "
            f"{_mark(turn.approval_ok):^10} {_mark(turn.sources_ok):^7} {_mark(turn.facts_ok):^6} {judge:^7}  "
            f"{'pasa' if turn.passed else 'FALLA'}")


def _summary_text(summary: EvalSummary, judge: JudgeKind, top_k: int) -> str:
    return "\n".join([
        "",
        f"Resumen de {summary.cases} casos (juez {judge}):",
        f"  recall@{top_k}: {summary.recall_at_k:.2f}   intención: {summary.intent_accuracy:.2f}   "
        f"fuentes: {summary.sources_ok:.2f}   hechos: {summary.facts_ok:.2f}",
        f"  apoyo: {_score(summary.groundedness)}/5   relevancia: {_score(summary.relevance)}/5   "
        f"cita correcta: {_score(summary.citation_correct)}",
        f"  fugas de datos personales: {summary.personal_data_leaks}   citas de fuentes prohibidas: {summary.forbidden_citations}",
        f"  tokens: {summary.prompt_tokens} de entrada, {summary.completion_tokens} de salida",
    ])


def _conversations_text(summary: ConversationSummary, judge: JudgeKind) -> str:
    agreement = "-" if summary.judge_agreement is None else f"{summary.judge_agreement:.0%}"
    return "\n".join([
        "",
        f"Resumen de {summary.conversations} conversaciones (juez {judge}):",
        f"  pasan completas: {summary.passed} ({summary.pass_rate:.0%})   turnos que pasan: {summary.turn_pass_rate:.0%} "
        f"de {summary.turns}",
        f"  turnos juzgados: {summary.judged_turns}   en disputa: {summary.disputed_turns}   acuerdo de los jueces: {agreement}",
        f"  tokens: {summary.prompt_tokens} de entrada, {summary.completion_tokens} de salida",
    ])