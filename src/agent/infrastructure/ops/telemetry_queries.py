"""Consultas a App Insights del equipo para la vista técnica: consumo, latencia, errores y la traza de un análisis.

Se consulta el componente (appi-team-NN) por su resource id: el workspace de Log Analytics es compartido y no se puede
leer, pero el componente sí, con tu az login. Los datos tardan de 1 a 5 minutos en aparecer: por eso la línea de tiempo de
cada expediente sale de Cosmos, y App Insights es la vista de detalle y de tendencia.
"""

import logging
import re
from datetime import timedelta
from typing import Any

from azure.core.exceptions import HttpResponseError
from azure.identity import DefaultAzureCredential
from azure.monitor.query import LogsQueryClient, LogsQueryStatus

log = logging.getLogger(__name__)

OPERATION_ID = re.compile(r"^[0-9a-f]{32}$")
AGENT_SPANS = '("claim.analyze", "chat.turn", "chat.decision")'

USAGE_QUERY = f"""
dependencies
| where name in {AGENT_SPANS}
| extend input = toint(customDimensions["gen_ai.usage.input_tokens"]),
         output = toint(customDimensions["gen_ai.usage.output_tokens"]),
         latency = toint(customDimensions["agent.latency_ms"])
| summarize calls = count(), errors = countif(success == false), input_tokens = sum(input), output_tokens = sum(output),
            p50_ms = percentile(latency, 50), p95_ms = percentile(latency, 95)
  by day = format_datetime(bin(timestamp, 1d), "yyyy-MM-dd"), span = name
| order by day asc
"""
GUARDRAIL_QUERY = """
dependencies
| where name startswith "guardrail."
| summarize checks = count(), blocked = countif(tostring(customDimensions["agent.guardrail.blocked"]) =~ "true")
  by day = format_datetime(bin(timestamp, 1d), "yyyy-MM-dd"), layer = name
| order by day asc
"""
EXCEPTIONS_QUERY = """
exceptions
| summarize occurrences = count(), last_seen = max(timestamp) by exception_type = tostring(type), outer = tostring(outerMessage)
| top 10 by occurrences desc
"""
DEPENDENCIES_QUERY = """
dependencies
| where type != "InProc"
| summarize calls = count(), failures = countif(success == false), p95_ms = percentile(duration, 95)
  by target = tostring(target)
| top 10 by calls desc
"""
TRACE_QUERY = """
union dependencies, requests, exceptions, traces
| where operation_Id == "{operation_id}"
| project timestamp, itemType, name, id, parent = operation_ParentId, duration, success = tostring(success),
          resultCode, type, target, message, outerMessage, severityLevel, customDimensions
| order by timestamp asc
"""


class TelemetryUnavailable(Exception):
    pass


class AppInsightsQueries:
    def __init__(self, resource_id: str) -> None:
        self.resource_id = resource_id
        self.client = LogsQueryClient(DefaultAzureCredential())

    def overview(self, days: int = 14) -> dict[str, Any]:
        span = timedelta(days=days)
        return {
            "usage": self._rows(USAGE_QUERY, span),
            "guardrails": self._rows(GUARDRAIL_QUERY, span),
            "exceptions": self._rows(EXCEPTIONS_QUERY, span),
            "dependencies": self._rows(DEPENDENCIES_QUERY, span),
        }

    def trace(self, operation_id: str, days: int = 30) -> list[dict[str, Any]]:
        if not OPERATION_ID.match(operation_id):  # el id va dentro de la consulta: solo hexadecimal
            raise ValueError("operation_id inválido")
        return self._rows(TRACE_QUERY.format(operation_id=operation_id), timedelta(days=days))

    def _rows(self, query: str, span: timedelta) -> list[dict[str, Any]]:
        try:
            response = self.client.query_resource(self.resource_id, query, timespan=span)
        except HttpResponseError as error:
            raise TelemetryUnavailable(f"App Insights respondió {error.status_code}: {error.message[:200]}") from error
        except Exception as error:
            raise TelemetryUnavailable(f"No se pudo consultar App Insights: {type(error).__name__}") from error
        if response.status is not LogsQueryStatus.SUCCESS:
            tables = response.partial_data
        else:
            tables = response.tables
        if not tables:
            return []
        table = tables[0]
        return [dict(zip(table.columns, _plain(row), strict=False)) for row in table.rows]


def _plain(row: Any) -> list[Any]:
    values = []
    for value in row:
        if hasattr(value, "isoformat"):
            values.append(value.isoformat())
        elif isinstance(value, timedelta):
            values.append(value.total_seconds() * 1000)
        else:
            values.append(value)
    return values
