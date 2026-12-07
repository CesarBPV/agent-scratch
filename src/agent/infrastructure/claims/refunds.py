import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

from agent.domain.claims import FeeStatus, LedgerFee, Resolution
from agent.domain.errors import AgentError, ErrorKind
from agent.domain.models import ToolCall, ToolStatus
from agent.domain.ports import FeeLedger, Tools

log = logging.getLogger(__name__)

REFUND_TOOL = "request_fee_refund"


class LedgerRefundGateway:
    """Implementa RefundGateway. Las comisiones que también existen en el MCP compartido se devuelven con su tool
    request_fee_refund (la acción sensible real del dominio); todas quedan marcadas como devueltas en el ledger.
    """

    def __init__(self, ledger: FeeLedger, tools: Tools | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.ledger = ledger
        self.tools = tools
        self.clock = clock

    def refund(self, fee: LedgerFee, amount: float, reason: str) -> Resolution:
        refund_id, channel = f"RFD-{uuid4().hex[:8].upper()}", "ledger"
        if fee.source == "mcp" and self.tools is not None:
            call = ToolCall(id=f"refund-{uuid4().hex[:8]}", name=REFUND_TOOL,
                            arguments={"fee_id": fee.id, "reason": reason[:300].ljust(5, ".")})
            result = self.tools.call(call)
            if result.status is not ToolStatus.OK:
                raise AgentError(ErrorKind.UPSTREAM, f"el MCP no registró la devolución: {result.content[:200]}")
            refund_id = json.loads(result.content).get("id", refund_id)
            channel = "mcp"
            log.info("devolución %s de %s registrada en el MCP", refund_id, fee.id)
        self.ledger.save_fee(fee.model_copy(update={"status": FeeStatus.REFUNDED, "refunded_amount": round(amount, 2)}))
        return Resolution(refund_id=refund_id, amount=round(amount, 2), channel=channel, executed_at=self.clock())
