"""Colas de trabajo: Azure Storage Queue (Azurite en local) y una en memoria para los tests.

El mensaje lleva solo el id (del reclamo o de la corrida): el estado vive en Cosmos. Entrega al menos una vez: un mensaje
que no se borra reaparece después del visibility timeout, y dequeue_count dice cuántas veces se entregó.
"""

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from azure.core.exceptions import AzureError, ResourceExistsError
from azure.storage.queue import QueueClient

from agent.domain.errors import AgentError, ErrorKind

log = logging.getLogger(__name__)


@dataclass
class Message:
    body: dict
    dequeue_count: int
    raw: Any = None


class StorageWorkQueue:
    """Implementa WorkQueue con Azure Storage Queue. Con Azurite: UseDevelopmentStorage=true."""

    def __init__(self, connection_string: str, name: str) -> None:
        self.name = name
        self.client = QueueClient.from_connection_string(connection_string, name)
        self._ensured = False

    def __str__(self) -> str:
        return f"{self.client.url}"

    def _ensure(self) -> None:
        if self._ensured:
            return
        try:
            self.client.create_queue()
        except ResourceExistsError:
            pass
        except AzureError as error:
            raise AgentError(ErrorKind.UPSTREAM, f"no se pudo abrir la cola {self.name}: {type(error).__name__}. "
                             "¿Está corriendo Azurite?") from error
        self._ensured = True

    def send(self, body: dict) -> None:
        self._ensure()
        try:
            self.client.send_message(json.dumps(body))
        except AzureError as error:
            raise AgentError(ErrorKind.UPSTREAM, f"no se pudo encolar en {self.name}: {type(error).__name__}") from error

    def receive(self, max_messages: int, visibility_timeout_s: int) -> list[Message]:
        self._ensure()
        try:
            page = self.client.receive_messages(max_messages=max_messages, messages_per_page=max_messages,
                                                visibility_timeout=visibility_timeout_s)
            received = []
            for raw in page:
                received.append(Message(body=_body(raw.content), dequeue_count=raw.dequeue_count or 1, raw=raw))
                if len(received) >= max_messages:
                    break
            return received
        except AzureError as error:
            raise AgentError(ErrorKind.UPSTREAM, f"no se pudo leer la cola {self.name}: {type(error).__name__}") from error

    def delete(self, message: Message) -> None:
        try:
            self.client.delete_message(message.raw)
        except AzureError as error:  # si ya no existe (otro lo borró o venció), no hay nada que hacer
            log.warning("no se pudo borrar un mensaje de %s: %s", self.name, type(error).__name__)

    def depth(self) -> int:
        self._ensure()
        try:
            return self.client.get_queue_properties().approximate_message_count or 0
        except AzureError:
            return -1


@dataclass
class _Stored:
    body: dict
    dequeue_count: int = 0
    visible_at: float = 0.0
    id: int = 0


@dataclass
class InMemoryWorkQueue:
    """La misma semántica en memoria: visibility timeout y dequeue_count. Para los tests."""

    items: list[_Stored] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _ids: int = 0

    def send(self, body: dict) -> None:
        with self._lock:
            self._ids += 1
            self.items.append(_Stored(body=body, id=self._ids))

    def receive(self, max_messages: int, visibility_timeout_s: int) -> list[Message]:
        now = time.monotonic()
        with self._lock:
            visible = [item for item in self.items if item.visible_at <= now][:max_messages]
            for item in visible:
                item.dequeue_count += 1
                item.visible_at = now + visibility_timeout_s
            return [Message(body=dict(item.body), dequeue_count=item.dequeue_count, raw=item.id) for item in visible]

    def delete(self, message: Message) -> None:
        with self._lock:
            self.items = [item for item in self.items if item.id != message.raw]

    def depth(self) -> int:
        return len(self.items)

    def release_all(self) -> None:
        """Test: vence el visibility timeout de todo lo que está en vuelo."""
        for item in self.items:
            item.visible_at = 0.0


def _body(content: str) -> dict:
    try:
        value = json.loads(content)
    except (TypeError, json.JSONDecodeError):
        return {"invalid": str(content)[:200]}
    return value if isinstance(value, dict) else {"invalid": str(content)[:200]}
