"""KPIs del proceso de reclamos, calculados de los expedientes: operación, calidad y eficiencia.

Los de tokens y latencia del modelo salen también de App Insights (telemetry_queries); estos salen de Cosmos, que tiene
cada decisión con su consumo apenas ocurre.
"""

from collections import Counter
from datetime import date, datetime, timedelta
from statistics import mean, median

from agent.domain.claims import Claim, ClaimStatus, Recommendation, business_days_between

OPEN = {ClaimStatus.RECEIVED, ClaimStatus.ANALYZING, ClaimStatus.PENDING_REVIEW, ClaimStatus.APPROVED,
        ClaimStatus.ESCALATED, ClaimStatus.FAILED}
CLOSED = {ClaimStatus.REFUNDED, ClaimStatus.REJECTED}


def compute_kpis(
    claims: list[Claim], now: datetime, price_input_per_million: float = 0.0, price_output_per_million: float = 0.0,
    days: int = 14,
) -> dict:
    today = now.date()
    decided = [claim for claim in claims if claim.decision is not None]
    reviewed = [claim for claim in claims if claim.review is not None]
    closed = [claim for claim in claims if claim.status in CLOSED]
    open_claims = [claim for claim in claims if claim.status in OPEN]

    to_recommendation = [
        (claim.decision.analyzed_at - claim.created_at).total_seconds() / 60
        for claim in decided if claim.decision.analyzed_at
    ]
    to_resolution = [(claim.review.reviewed_at - claim.created_at).total_seconds() / 3600 for claim in reviewed]
    within_sla = [claim.review.reviewed_at.date() <= claim.due_on for claim in reviewed]
    overdue = [claim for claim in open_claims if claim.due_on < today]
    due_soon = [claim for claim in open_claims if 0 <= business_days_between(today, claim.due_on) <= 3]

    durations = sorted(claim.decision.duration_ms for claim in decided)
    prompt = sum(claim.decision.usage.prompt_tokens for claim in decided)
    completion = sum(claim.decision.usage.completion_tokens for claim in decided)
    cost = (prompt * price_input_per_million + completion * price_output_per_million) / 1_000_000
    agreements = [claim.review.agreed_with_ai for claim in reviewed if claim.review.agreed_with_ai is not None]
    analyzed_times = [claim.decision.analyzed_at for claim in decided if claim.decision.analyzed_at]

    return {
        "generated_at": now.isoformat(),
        "operations": {
            "total": len(claims),
            "open": len(open_claims),
            "pending_review": sum(claim.status is ClaimStatus.PENDING_REVIEW for claim in claims),
            "escalated": sum(claim.status is ClaimStatus.ESCALATED for claim in claims),
            "failed": sum(claim.status is ClaimStatus.FAILED for claim in claims),
            "closed": len(closed),
            "received_24h": sum(now - claim.created_at <= timedelta(hours=24) for claim in claims),
            "avg_minutes_to_recommendation": _round(mean(to_recommendation)) if to_recommendation else None,
            "avg_hours_to_resolution": _round(mean(to_resolution)) if to_resolution else None,
            "sla_compliance": _rate(within_sla),
            "overdue": len(overdue),
            "due_in_3_business_days": len(due_soon),
            "refunded_amount": round(sum(claim.resolution.amount for claim in claims if claim.resolution), 2),
            "refunded_count": sum(claim.resolution is not None for claim in claims),
            "by_status": dict(Counter(claim.status.value for claim in claims)),
        },
        "quality": {
            "analyst_agreement": _rate(agreements),
            "reviewed": len(reviewed),
            "amount_edit_rate": _rate([claim.review.amount_edited for claim in reviewed]),
            "rules_llm_agreement": _rate([claim.decision.agreement for claim in decided]),
            "ai_escalation_rate": _rate([claim.decision.recommendation is Recommendation.ESCALATE for claim in decided]),
            "guardrail_blocks": sum(claim.decision.blocked is not None for claim in decided),
            "avg_confidence": _round(mean(claim.decision.confidence for claim in decided)) if decided else None,
            "recommendations": dict(Counter(claim.decision.recommendation.value for claim in decided)),
        },
        "efficiency": {
            "analyzed": len(decided),
            "analyzed_last_hour": sum(now - moment <= timedelta(hours=1) for moment in analyzed_times),
            "analyzed_24h": sum(now - moment <= timedelta(hours=24) for moment in analyzed_times),
            "p50_analysis_ms": int(median(durations)) if durations else None,
            "p95_analysis_ms": durations[min(len(durations) - 1, int(0.95 * len(durations)))] if durations else None,
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "tokens_per_case": _round((prompt + completion) / len(decided)) if decided else None,
            "cost_total": round(cost, 4) if cost else None,
            "cost_per_case": round(cost / len(decided), 5) if cost and decided else None,
        },
        "daily": _daily(claims, today, days),
    }


def _daily(claims: list[Claim], today: date, days: int) -> list[dict]:
    rows = {today - timedelta(days=offset): {"received": 0, "analyzed": 0, "reviewed": 0, "refunded": 0, "tokens": 0}
            for offset in range(days - 1, -1, -1)}
    for claim in claims:
        if (row := rows.get(claim.created_at.date())) is not None:
            row["received"] += 1
        if claim.decision and claim.decision.analyzed_at and (row := rows.get(claim.decision.analyzed_at.date())) is not None:
            row["analyzed"] += 1
            row["tokens"] += claim.decision.usage.prompt_tokens + claim.decision.usage.completion_tokens
        if claim.review and (row := rows.get(claim.review.reviewed_at.date())) is not None:
            row["reviewed"] += 1
        if claim.resolution and (row := rows.get(claim.resolution.executed_at.date())) is not None:
            row["refunded"] += 1
    return [{"day": day.isoformat(), **values} for day, values in rows.items()]


def _rate(values: list[bool]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def _round(value: float) -> float:
    return round(value, 2)
