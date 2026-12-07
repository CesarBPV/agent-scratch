"""Evaluación de reclamos, para que el analista mida al agente.

- Offline: el set etiquetado (evals/claims/<dominio>.jsonl) contra el agente, sin crear expedientes ni devolver nada.
  ¿Esta versión recomienda lo correcto, con el monto correcto y por la razón correcta? ¿Empeoró algo que antes pasaba?
- Online: los reclamos reales que ya revisó un analista. Cada revisión es una etiqueta gratis: ¿el analista estuvo de
  acuerdo con el agente? Además, un juez califica si la carta al cliente se apoya en el tarifario y en la evidencia.
"""

import logging
import random
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from statistics import mean
from uuid import uuid4

from agent.domain.claims import (
    Claim,
    ClaimDecision,
    EvalCaseResult,
    EvalKind,
    EvalRun,
    EvalStatus,
    EvalTrigger,
    LabeledClaim,
    Recommendation,
)
from agent.domain.knowledge import Chunk, SearchHit
from agent.domain.ports import ClaimRepository, EvalStore, Judge

log = logging.getLogger(__name__)

AMOUNT_TOLERANCE = 0.005
PROGRESS_EVERY = 3  # cada cuántos casos se guarda el avance de la corrida

Assess = Callable[[LabeledClaim], ClaimDecision]


def score_offline(run_id: str, case: LabeledClaim, decision: ClaimDecision | None, error: str = "") -> EvalCaseResult:
    base = EvalCaseResult(
        id=f"{run_id}-{case.id}", run_id=run_id, case_id=case.id, scenario=case.scenario,
        expected_recommendation=case.expected_recommendation, expected_amount=case.expected_amount,
        expected_findings=case.expected_findings, error=error,
    )
    if decision is None:
        return base
    kinds = [finding.kind for finding in decision.findings]
    recommendation_ok = decision.recommendation == case.expected_recommendation
    amount_ok = abs(decision.refund_amount - case.expected_amount) <= AMOUNT_TOLERANCE
    findings_ok = set(case.expected_findings) <= set(kinds)
    return base.model_copy(update={
        "actual_recommendation": decision.recommendation, "actual_amount": decision.refund_amount,
        "actual_findings": kinds, "recommendation_ok": recommendation_ok, "amount_ok": amount_ok,
        "findings_ok": findings_ok, "agreement": decision.agreement, "latency_ms": decision.duration_ms,
        "prompt_tokens": decision.usage.prompt_tokens, "completion_tokens": decision.usage.completion_tokens,
        "passed": recommendation_ok and amount_ok and findings_ok,
    })


def summarize_offline(results: list[EvalCaseResult], labels: dict[str, LabeledClaim]) -> tuple[dict[str, float], dict[str, dict[str, float]]]:
    scored = [result for result in results if not result.error]
    metrics: dict[str, float] = {
        "cases": len(results),
        "errors": len(results) - len(scored),
        "pass_rate": _rate([result.passed for result in results]),
        "recommendation_accuracy": _rate([bool(result.recommendation_ok) for result in results]),
        "amount_accuracy": _rate([bool(result.amount_ok) for result in results]),
        "findings_recall": _rate([bool(result.findings_ok) for result in results]),
        "amount_mae": round(mean(abs((result.actual_amount or 0) - (result.expected_amount or 0)) for result in scored), 4)
        if scored else 0.0,
        "rules_llm_agreement": _rate([bool(result.agreement) for result in scored]),
        "escalation_rate": _rate([result.actual_recommendation is Recommendation.ESCALATE for result in scored]),
        **_usage(scored),
    }
    breakdown: dict[str, dict[str, float]] = {}
    for result in results:
        label = labels.get(result.case_id)
        keys = [f"esperado:{result.expected_recommendation.value}"] if result.expected_recommendation else []
        keys += [f"tag:{tag}" for tag in (label.tags if label else [])]
        for key in keys:
            group = breakdown.setdefault(key, {"cases": 0, "passed": 0})
            group["cases"] += 1
            group["passed"] += int(result.passed)
    for group in breakdown.values():
        group["pass_rate"] = round(group["passed"] / group["cases"], 4) if group["cases"] else 0.0
    return metrics, breakdown


def online_results(run_id: str, claims: list[Claim]) -> list[EvalCaseResult]:
    """Una fila por reclamo revisado que tenía recomendación del agente: lo que dijo el agente contra lo que decidió el analista."""
    results = []
    for claim in claims:
        if claim.review is None or claim.decision is None:
            continue
        decision, review = claim.decision, claim.review
        analyst = Recommendation(review.action.value)
        results.append(EvalCaseResult(
            id=f"{run_id}-{claim.id}", run_id=run_id, case_id=claim.id, scenario=claim.fee_description,
            expected_recommendation=analyst, actual_recommendation=decision.recommendation,
            expected_amount=review.refund_amount if analyst is Recommendation.APPROVE else 0.0,
            actual_amount=decision.refund_amount, actual_findings=[finding.kind for finding in decision.findings],
            recommendation_ok=bool(review.agreed_with_ai),
            amount_ok=not review.amount_edited, agreement=review.agreed_with_ai,
            latency_ms=decision.duration_ms, prompt_tokens=decision.usage.prompt_tokens,
            completion_tokens=decision.usage.completion_tokens, passed=bool(review.agreed_with_ai) and not review.amount_edited,
        ))
    return results


def summarize_online(results: list[EvalCaseResult], claims: list[Claim]) -> tuple[dict[str, float], dict[str, dict[str, float]]]:
    reviewed = {claim.id: claim for claim in claims if claim.review is not None and claim.decision is not None}
    judged = [result.groundedness for result in results if result.groundedness is not None]
    to_review = [
        (claim.review.reviewed_at - claim.decision.analyzed_at).total_seconds() / 3600
        for claim in reviewed.values() if claim.decision.analyzed_at
    ]
    metrics: dict[str, float] = {
        "cases": len(results),
        "analyst_agreement": _rate([bool(result.agreement) for result in results]),
        "override_rate": _rate([not result.agreement for result in results]),
        "amount_edit_rate": _rate([result.amount_ok is False for result in results]),
        "ai_escalation_rate": _rate([result.actual_recommendation is Recommendation.ESCALATE for result in results]),
        "avg_confidence": round(mean(claim.decision.confidence for claim in reviewed.values()), 4) if reviewed else 0.0,
        "judged": len(judged),
        "groundedness": round(mean(judged), 3) if judged else 0.0,
        "avg_hours_to_review": round(mean(to_review), 2) if to_review else 0.0,
        **_usage(results),
    }
    breakdown: dict[str, dict[str, float]] = {}
    for result in results:
        key = f"agente:{result.actual_recommendation.value}" if result.actual_recommendation else "agente:-"
        group = breakdown.setdefault(key, {"cases": 0, "passed": 0})
        group["cases"] += 1
        group["passed"] += int(bool(result.agreement))
    for group in breakdown.values():
        group["pass_rate"] = round(group["passed"] / group["cases"], 4) if group["cases"] else 0.0
    return metrics, breakdown


def regressions(previous: list[EvalCaseResult], current: list[EvalCaseResult]) -> list[str]:
    passed_before = {result.case_id for result in previous if result.passed}
    return sorted(result.case_id for result in current if result.case_id in passed_before and not result.passed)


def judge_fragments(claim: Claim) -> list[SearchHit]:
    """Lo que el juez ve: los fragmentos del tarifario que usó el agente y la evidencia del banco (los hallazgos)."""
    decision = claim.decision
    assert decision is not None
    hits = [
        SearchHit(chunk=Chunk(id=fragment.chunk_id or f"ctx-{number}", content=fragment.content, doc_type="context",
                              section=fragment.section, source=fragment.source), score=1.0)
        for number, fragment in enumerate(decision.context, 1)
    ]
    evidence = "\n".join(
        [f"Comisión reclamada: {claim.fee_description} del {claim.fee_date} por S/ {claim.fee_amount:.2f}.",
         f"Monto que calcularon las reglas: S/ {decision.refund_amount:.2f}."]
        + [f"- {finding.kind.value}: {finding.detail}" for finding in decision.findings]
    )
    hits.append(SearchHit(chunk=Chunk(id="evidence", content=evidence, doc_type="evidence", section="Evidencia del banco",
                                      source="ledger"), score=1.0))
    return hits


class ClaimEvaluator:
    """Ejecuta una corrida y guarda su avance, para que el backoffice muestre la barra de progreso y el resultado."""

    def __init__(
        self,
        store: EvalStore,
        claims: ClaimRepository,
        labels: list[LabeledClaim],
        assess: Assess,
        judge: Judge | None = None,
        agent_info: Callable[[], dict[str, str]] = dict,
        concurrency: int = 2,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.store = store
        self.claims = claims
        self.labels = labels
        self.assess = assess
        self.judge = judge
        self.agent_info = agent_info
        self.concurrency = concurrency
        self.clock = clock

    def create(self, kind: EvalKind, trigger: EvalTrigger, requested_by: str = "") -> EvalRun:
        now = self.clock()
        run = EvalRun(id=f"run-{now:%y%m%d%H%M%S}-{uuid4().hex[:4]}", kind=kind, trigger=trigger, requested_by=requested_by,
                      created_at=now)
        self.store.save_run(run)
        return run

    def run(self, run_id: str, window_days: int = 7, judge_sample: int = 10) -> EvalRun:
        run = self.store.get_run(run_id)
        if run is None:
            raise ValueError(f"no existe la corrida {run_id}")
        if run.status not in (EvalStatus.QUEUED, EvalStatus.FAILED):
            log.info("la corrida %s ya está %s: no se repite", run_id, run.status)
            return run
        info = self._agent_info()
        run = run.model_copy(update={"status": EvalStatus.RUNNING, "started_at": self.clock(), "done": 0, "error": "",
                                     "agent_url": info.get("url", ""), "agent_version": info.get("version", ""),
                                     "model": info.get("claims_model", "")})
        self.store.save_run(run)
        try:
            run = self._offline(run) if run.kind is EvalKind.OFFLINE else self._online(run, window_days, judge_sample)
        except Exception as error:
            log.exception("la corrida %s falló", run_id)
            run = run.model_copy(update={"status": EvalStatus.FAILED, "error": f"{type(error).__name__}: {error}"[:500],
                                         "finished_at": self.clock()})
        self.store.save_run(run)
        return run

    def _offline(self, run: EvalRun) -> EvalRun:
        run = run.model_copy(update={"total": len(self.labels)})
        self.store.save_run(run)
        results: list[EvalCaseResult] = []

        def one(case: LabeledClaim) -> EvalCaseResult:
            try:
                return score_offline(run.id, case, self.assess(case))
            except Exception as error:  # un caso que falla no tumba la corrida: queda como error
                return score_offline(run.id, case, None, f"{type(error).__name__}: {error}"[:300])

        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            for future in as_completed([pool.submit(one, case) for case in self.labels]):
                result = future.result()
                results.append(result)
                self.store.save_results([result])
                if len(results) % PROGRESS_EVERY == 0:
                    self.store.save_run(run.model_copy(update={"done": len(results)}))
        metrics, breakdown = summarize_offline(results, {case.id: case for case in self.labels})
        previous = self._previous(run)
        return run.model_copy(update={
            "status": EvalStatus.DONE, "done": len(results), "finished_at": self.clock(), "metrics": metrics,
            "breakdown": breakdown, "regressions": regressions(self.store.results(previous.id), results) if previous else [],
        })

    def _online(self, run: EvalRun, window_days: int, judge_sample: int) -> EvalRun:
        since = self.clock() - timedelta(days=window_days)
        claims = [claim for claim in self.claims.find(limit=1000)
                  if claim.review is not None and claim.decision is not None and claim.review.reviewed_at >= since]
        results = online_results(run.id, claims)
        run = run.model_copy(update={"total": len(results)})
        self.store.save_run(run)
        if self.judge is not None and judge_sample:
            by_id = {claim.id: claim for claim in claims}
            sample = random.Random(run.id).sample(results, min(judge_sample, len(results)))
            for number, result in enumerate(sample, 1):
                claim = by_id[result.case_id]
                verdict = self.judge.evaluate(claim.reason, judge_fragments(claim), claim.decision.customer_letter,
                                              claim.decision.citations)
                judged = result.model_copy(update={"groundedness": verdict.groundedness, "judge_reasoning": verdict.reasoning})
                results[results.index(result)] = judged
                self.store.save_run(run.model_copy(update={"done": number}))
        self.store.save_results(results)
        metrics, breakdown = summarize_online(results, claims)
        return run.model_copy(update={"status": EvalStatus.DONE, "done": len(results), "finished_at": self.clock(),
                                      "metrics": metrics, "breakdown": breakdown})

    def _previous(self, run: EvalRun) -> EvalRun | None:
        return next((other for other in self.store.runs(limit=50)
                     if other.id != run.id and other.kind is run.kind and other.status is EvalStatus.DONE), None)

    def _agent_info(self) -> dict[str, str]:
        try:
            return self.agent_info()
        except Exception as error:  # sin versión igual se evalúa; la corrida falla después si el agente no responde
            log.warning("no se pudo leer la versión del agente: %s", error)
            return {}


def _rate(values: list[bool]) -> float:
    return round(sum(values) / len(values), 4) if values else 0.0


def _usage(results: list[EvalCaseResult]) -> dict[str, float]:
    if not results:
        return {"avg_latency_ms": 0.0, "p95_latency_ms": 0.0, "prompt_tokens": 0.0, "completion_tokens": 0.0,
                "tokens_per_case": 0.0}
    latencies = sorted(result.latency_ms for result in results)
    prompt = sum(result.prompt_tokens for result in results)
    completion = sum(result.completion_tokens for result in results)
    return {
        "avg_latency_ms": round(mean(latencies), 1),
        "p95_latency_ms": float(latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))]),
        "prompt_tokens": float(prompt),
        "completion_tokens": float(completion),
        "tokens_per_case": round((prompt + completion) / len(results), 1),
    }
