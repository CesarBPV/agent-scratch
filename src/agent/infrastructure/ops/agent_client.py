"""Cliente HTTP del agente para los servicios locales. El agente puede correr en local o en ACA: solo cambia la URL y,
para ACA, el scope del token de Entra (el mismo patrón que dev/chat.py).
"""

import logging
from datetime import date
from typing import Any
from urllib.parse import quote

import httpx
from azure.identity import DefaultAzureCredential, get_bearer_token_provider

from agent.domain.claims import Analysis, ClaimDecision

log = logging.getLogger(__name__)


class AgentCallError(Exception):
    def __init__(self, status: int, kind: str, detail: str) -> None:
        super().__init__(f"agente HTTP {status} {kind}: {detail}")
        self.status = status
        self.kind = kind
        self.detail = detail


class AgentClient:
    def __init__(self, base_url: str, scope: str = "", timeout_s: float = 120.0, transport: httpx.BaseTransport | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = get_bearer_token_provider(DefaultAzureCredential(), scope) if scope else None
        self.http = httpx.Client(base_url=self.base_url, timeout=timeout_s, transport=transport)

    def __str__(self) -> str:
        return self.base_url

    def analyze(self, claim_id: str) -> dict[str, Any]:
        return self._post(f"/claims/{claim_id}/analyze")

    def assess(self, customer_id: str, fee_id: str, reason: str, claim_date: date) -> ClaimDecision:
        body = self._post("/claims/assess", {"customer_id": customer_id, "fee_id": fee_id, "reason": reason,
                                             "claim_date": claim_date.isoformat()})
        return Analysis.model_validate(body).decision

    def resolve(self, claim_id: str) -> dict[str, Any]:
        return self._post(f"/claims/{claim_id}/resolve")

    def analyst_chat(self, message: str, session_id: str | None = None, claim_id: str | None = None) -> dict[str, Any]:
        return self._post("/analyst/chat", {"message": message, "session_id": session_id, "claim_id": claim_id})

    def knowledge_documents(self) -> Any:
        return self._request("GET", "/knowledge/documents")

    def knowledge_document(self, source: str) -> Any:
        return self._request("GET", f"/knowledge/documents/{quote(source, safe='')}")

    def knowledge_search(self, query: str, as_of: str | None = None, top_k: int = 5) -> Any:
        return self._post("/knowledge/search", {"query": query, "as_of": as_of, "top_k": top_k})

    def version(self) -> dict[str, Any]:
        return self._request("GET", "/version")

    def _post(self, path: str, body: dict | None = None) -> dict[str, Any]:
        return self._request("POST", path, body)

    def _request(self, method: str, path: str, body: dict | None = None) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self.token()}"} if self.token else {}
        try:
            response = self.http.request(method, path, json=body, headers=headers)
        except httpx.TimeoutException as error:
            raise AgentCallError(504, "timeout", f"el agente no respondió a tiempo ({self.base_url})") from error
        except httpx.HTTPError as error:
            raise AgentCallError(503, "unreachable", f"no se pudo conectar con el agente en {self.base_url}: "
                                 f"{type(error).__name__}") from error
        if response.is_success:
            return response.json()
        try:
            payload = response.json()
            kind, detail = payload.get("error", "http"), payload.get("detail", response.text)
        except ValueError:
            kind, detail = "http", response.text[:300]
        if not isinstance(detail, str):
            detail = str(detail)[:300]
        raise AgentCallError(response.status_code, str(kind), detail)
