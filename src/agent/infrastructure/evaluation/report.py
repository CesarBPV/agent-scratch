"""S11: el reporte de evaluación que se versiona y el control que hace el CI antes de desplegar.

El CI no tiene acceso a los datos de Azure: no puede llamar a los jueces. Por eso el capitán corre la evaluación,
versiona el reporte y el CI solo comprueba que el reporte aprueba y que corresponde al código que se va a desplegar.
"""

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from agent.domain.evaluation import ConversationResult, ConversationSummary

# lo que decide cómo responde el agente: el código, los prompts y skills que carga, y las conversaciones mismas
BEHAVIOR = ["src/**/*.py", "src/agent/infrastructure/prompts/*.md", "src/agent/infrastructure/skills/*.md",
            "evals/conversations/*.jsonl"]
STALE = "el reporte no corresponde al código actual: vuelve a correr uv run eval --conversations --report"


def report_path(root: Path, domain: str) -> Path:
    return root / "evals" / "reports" / f"{domain}.json"


def fingerprint(root: Path) -> str:
    """Un hash de esos archivos. Los fines de línea se normalizan: el checkout de Windows usa CRLF y el del CI, LF."""
    files = {path for pattern in BEHAVIOR for path in root.glob(pattern) if "__pycache__" not in path.parts}
    digest = hashlib.sha256()
    for path in sorted(files, key=lambda path: path.relative_to(root).as_posix()):
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
        digest.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def build_report(root: Path, domain: str, judge: str, results: list[ConversationResult], summary: ConversationSummary,
                 previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Lo justo para revisarlo en el PR: cada control por turno, sin el texto de las respuestas (eso queda en data/eval)."""
    passed_before = {conversation["id"] for conversation in (previous or {}).get("conversations", []) if conversation["passed"]}
    return {
        "fingerprint": fingerprint(root),
        "domain": domain,
        "judge": judge,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "summary": summary.model_dump(),
        "regressions": [result.case_id for result in results if result.case_id in passed_before and not result.passed],
        "conversations": [
            {"id": result.case_id, "passed": result.passed, "disputed": result.disputed,
             "turns": [turn.model_dump(mode="json", exclude={"message", "answer", "usage"}) for turn in result.turns]}
            for result in results
        ],
    }


def read_report(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def check_report(report: dict[str, Any], root: Path, fail_under: float) -> list[str]:
    """Los motivos para no desplegar. Lista vacía: el reporte aprueba."""
    problems = []
    if report["fingerprint"] != fingerprint(root):
        problems.append(STALE)
    if report["judge"] != "panel":
        problems.append(f"el reporte usó el juez {report['judge']}: para desplegar, corre la evaluación con --judge panel")
    pass_rate = report["summary"]["pass_rate"]
    if pass_rate < fail_under:
        problems.append(f"pasan el {pass_rate:.0%} de las conversaciones; el mínimo para desplegar es {fail_under:.0%}")
    if report["regressions"]:
        problems.append(f"conversaciones que antes pasaban y ahora fallan: {', '.join(report['regressions'])}")
    return problems