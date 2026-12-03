"""decision-1: un modelo de decisión de Foundry. Recibe un estado y preguntas; devuelve números, nunca texto.

S5 lo usa como juez y S12 como guardrail: el mismo cliente, con otras preguntas.
"""

import http.client
import json
import time
import urllib.error
import urllib.request
from typing import Any

from agent.domain.errors import AgentError, ErrorKind
from agent.infrastructure.llm.credentials import Credential

RETRY_DELAY_S = 0.5  # S12: el guardrail corre en cada turno; una espera corta antes del único reintento


class DecisionClient:
    def __init__(self, endpoint: str, credential: Credential, timeout_s: float) -> None:
        self.url = f"{endpoint.rstrip('/')}/providers/microsoft/v1/systemone"
        self.credential = credential
        self.timeout_s = timeout_s

    def post(self, body: dict[str, Any]) -> dict[str, Any]:
        """S12: una falla pasajera (429, 5xx, timeout, conexión) se reintenta una vez; un 4xx o una respuesta rota, no."""
        try:
            return self._post(body)
        except TransientError:
            time.sleep(RETRY_DELAY_S)
            return self._post(body)

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        request = urllib.request.Request(
            self.url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", **_authorization(self.credential)},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            failure = TransientError if error.code == 429 or error.code >= 500 else AgentError
            raise failure(ErrorKind.UPSTREAM, f"decision-1 respondió {error.code}") from error
        except TimeoutError as error:
            raise TransientError(ErrorKind.TIMEOUT, "decision-1 no respondió a tiempo") from error
        except urllib.error.URLError as error:
            raise TransientError(ErrorKind.UPSTREAM, f"no se pudo llamar a decision-1: {error.reason}") from error
        except (ConnectionError, http.client.HTTPException) as error:  # la conexión se cortó a mitad de la respuesta
            raise TransientError(ErrorKind.UPSTREAM, f"decision-1 cortó la respuesta: {error}") from error
        except json.JSONDecodeError as error:  # un gateway que responde HTML en vez de JSON
            raise AgentError(ErrorKind.INVALID_OUTPUT, "decision-1 no respondió JSON") from error


class TransientError(AgentError):
    """Una falla de decision-1 que puede no repetirse: post() la reintenta una vez."""


def number(answers: dict[str, Any], question: str, field: str) -> float:
    """El número que respondió decision-1 a una pregunta: "score" o la probabilidad de "noul"."""
    answer = answers.get(question, {})
    if not isinstance(answer.get(field), int | float):
        raise AgentError(ErrorKind.INVALID_OUTPUT, f"decision-1 no devolvió un número para {question}: {answer}")
    return float(answer[field])


def _authorization(credential: Credential) -> dict[str, str]:
    # Entra ID: un token renovable (az login o Managed Identity). Una key fija solo la usa el mock
    return {"Authorization": f"Bearer {credential()}"} if callable(credential) else {"api-key": credential}