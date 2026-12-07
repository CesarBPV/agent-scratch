from enum import StrEnum


class ErrorKind(StrEnum):
    TIMEOUT = "timeout"
    RATE_LIMIT = "rate_limit"
    INVALID_OUTPUT = "invalid_output"
    UPSTREAM = "upstream"
    NOT_FOUND = "not_found"  # S8: no hay una acción pendiente con ese id en la sesión
    CONFLICT = "conflict"  # reclamos: otro proceso cambió el expediente, o la transición no vale desde su estado
    INVALID_REQUEST = "invalid_request"  # reclamos: el pedido no tiene sentido (p. ej. la comisión no es del cliente)
    CONTENT_FILTERED = "content_filtered"  # el filtro de contenido de Azure rechazó el prompt (p. ej. jailbreak)
    # T3: TOOL_ERROR, APPROVAL_REJECTED


class AgentError(Exception):
    """Falla controlada de un turno: infrastructure la produce y la API la traduce a HTTP según kind."""

    def __init__(self, kind: ErrorKind, detail: str) -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind = kind
        self.detail = detail
