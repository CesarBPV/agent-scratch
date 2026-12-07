"""El worker local: consume la cola de reclamos, barre los atascados, corre las evaluaciones y las programa.

    uv run claims-worker                 # todo
    uv run claims-worker --no-scheduler  # sin evaluaciones programadas

Cuatro bucles en hilos de un mismo proceso. Cada uno es independiente: si el agente no responde, la cola espera y el
barrido sigue; si App Insights no está, nada de esto lo nota.
"""

import argparse
import logging
import signal
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from agent.application.claim_evaluation import ClaimEvaluator
from agent.application.claim_service import ClaimWorkflow
from agent.domain.claims import EvalKind, EvalTrigger
from agent.domain.errors import AgentError, ErrorKind
from agent.domain.ports import EvalStore, WorkQueue
from agent.infrastructure.ops.agent_client import AgentCallError, AgentClient
from agent.infrastructure.ops.queue import Message
from agent.infrastructure.ops.services import build_services

log = logging.getLogger("agent.ops.worker")

IDLE_WAIT_S = 2.0
DONE_STATUSES = {404, 409}  # el reclamo no existe o ya no está para analizar: el mensaje sobra
ERROR_WAIT_S = 5.0


class ClaimsConsumer:
    """Toma mensajes de a `concurrency`, le pide al agente que analice cada reclamo y borra el mensaje si terminó.

    Si el agente falla, el mensaje no se borra: reaparece tras el visibility timeout (reintento con espera). Tras
    max_dequeue entregas se descarta; el reclamo queda en Cosmos y el barrido o el analista lo retoman.
    """

    def __init__(self, queue: WorkQueue, agent: AgentClient, concurrency: int, visibility_timeout_s: int, max_dequeue: int) -> None:
        self.queue = queue
        self.agent = agent
        self.concurrency = concurrency
        self.visibility_timeout_s = visibility_timeout_s
        self.max_dequeue = max_dequeue
        self.pool = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="claim")

    def poll(self) -> int:
        messages = self.queue.receive(self.concurrency, self.visibility_timeout_s)
        for future in [self.pool.submit(self.process, message) for message in messages]:
            future.result()
        return len(messages)

    def process(self, message: Message) -> str:
        claim_id = message.body.get("claim_id")
        if not claim_id:
            log.warning("mensaje sin claim_id descartado: %s", message.body)
            self.queue.delete(message)
            return "invalid"
        started = time.perf_counter()
        try:
            claim = self.agent.analyze(claim_id)
        except AgentCallError as error:
            if error.status in DONE_STATUSES:
                log.info("%s: %s (%s), mensaje descartado", claim_id, error.detail, error.status)
                self.queue.delete(message)
                return "skipped"
            if message.dequeue_count >= self.max_dequeue:
                log.error("%s: falló %d veces (%s); se descarta el mensaje, el barrido o el analista lo retoman",
                          claim_id, message.dequeue_count, error)
                self.queue.delete(message)
                return "poisoned"
            log.warning("%s: falló el intento %d (%s); vuelve en %d s", claim_id, message.dequeue_count, error,
                        self.visibility_timeout_s)
            return "retry"
        decision = claim.get("decision") or {}
        log.info("%s → %s S/ %s en %.1f s", claim_id, decision.get("recommendation"), decision.get("refund_amount"),
                 time.perf_counter() - started)
        self.queue.delete(message)
        return "done"


class Sweeper:
    """La red de seguridad: reclamos recibidos que nadie tomó (falló el encolado) y análisis abandonados."""

    def __init__(self, workflow: ClaimWorkflow, queue: WorkQueue, stuck_after: timedelta) -> None:
        self.workflow = workflow
        self.queue = queue
        self.stuck_after = stuck_after

    def sweep(self) -> int:
        stuck = self.workflow.stuck(self.stuck_after)
        for claim in stuck:
            self.queue.send({"claim_id": claim.id})
            self.workflow.queued(claim.id, f"Reencolado por el barrido ({claim.status.value} sin avanzar)")
        if stuck:
            log.info("barrido: %d reclamos reencolados", len(stuck))
        return len(stuck)


class EvalConsumer:
    def __init__(self, queue: WorkQueue, evaluator: ClaimEvaluator, store: EvalStore, visibility_timeout_s: int) -> None:
        self.queue = queue
        self.evaluator = evaluator
        self.store = store
        # una corrida offline completa tarda minutos: el mensaje no debe reaparecer mientras corre
        self.visibility_timeout_s = max(visibility_timeout_s, 1800)

    def poll(self) -> int:
        messages = self.queue.receive(1, self.visibility_timeout_s)
        for message in messages:
            run_id = message.body.get("run_id")
            if run_id:
                schedule = self.store.schedule()
                run = self.evaluator.run(run_id, window_days=schedule.online_window_days,
                                         judge_sample=schedule.online_judge_sample)
                log.info("evaluación %s (%s) → %s %s", run.id, run.kind.value, run.status.value,
                         {key: run.metrics[key] for key in list(run.metrics)[:4]})
            self.queue.delete(message)
        return len(messages)


class EvalScheduler:
    """Encola las evaluaciones programadas una vez al día, a la hora que guardó el backoffice."""

    def __init__(self, store: EvalStore, evaluator: ClaimEvaluator, queue: WorkQueue,
                 clock: Callable[[], datetime] = lambda: datetime.now().astimezone()) -> None:
        self.store = store
        self.evaluator = evaluator
        self.queue = queue
        self.clock = clock

    def tick(self) -> list[str]:
        schedule = self.store.schedule()
        now = self.clock()
        fired: list[str] = []
        due = {
            EvalKind.OFFLINE: schedule.offline_enabled and _due(now, schedule.offline_time, schedule.last_offline),
            EvalKind.ONLINE: schedule.online_enabled and _due(now, schedule.online_time, schedule.last_online),
        }
        if not any(due.values()):
            return fired
        update = {"last_offline": now.date()} if due[EvalKind.OFFLINE] else {}
        update |= {"last_online": now.date()} if due[EvalKind.ONLINE] else {}
        try:  # primero se marca el día (con etag): si hay dos schedulers, solo uno gana y encola
            self.store.save_schedule(schedule.model_copy(update=update))
        except AgentError as error:
            if error.kind is ErrorKind.CONFLICT:
                return fired
            raise
        for kind, is_due in due.items():
            if is_due:
                run = self.evaluator.create(kind, EvalTrigger.SCHEDULED, "scheduler")
                self.queue.send({"run_id": run.id})
                fired.append(run.id)
                log.info("evaluación %s programada encolada: %s", kind.value, run.id)
        return fired


def _due(now: datetime, at: str, last: date | None) -> bool:
    hour, minute = (int(part) for part in at.split(":"))
    return (now.hour, now.minute) >= (hour, minute) and last != now.date()


def _loop(name: str, stop: threading.Event, step: Callable[[], int | list | None], idle_s: float) -> None:
    log.info("%s: iniciado", name)
    while not stop.is_set():
        try:
            worked = step()
        except Exception as error:  # un bucle no se cae por una falla pasajera (Azurite, Cosmos, el agente)
            log.warning("%s: %s", name, error)
            stop.wait(ERROR_WAIT_S)
            continue
        if not worked:
            stop.wait(idle_s)
    log.info("%s: detenido", name)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--no-scheduler", action="store_true", help="sin evaluaciones programadas")
    parser.add_argument("--no-evals", action="store_true", help="no corre evaluaciones (ni manuales ni programadas)")
    arguments = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("azure").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    services = build_services(with_judge=not arguments.no_evals)
    ops = services.ops
    log.info("agente: %s · cola: %s · concurrencia %d", services.agent, services.claims_queue, ops.worker_concurrency)

    consumer = ClaimsConsumer(services.claims_queue, services.agent, ops.worker_concurrency, ops.visibility_timeout_s,
                              ops.max_dequeue)
    sweeper = Sweeper(services.workflow, services.claims_queue, timedelta(seconds=ops.stuck_after_s))
    stop = threading.Event()
    loops: list[tuple[str, Callable, float]] = [
        ("reclamos", consumer.poll, IDLE_WAIT_S),
        ("barrido", lambda: (sweeper.sweep(), None)[1], ops.sweep_interval_s),
    ]
    if not arguments.no_evals:
        evals = EvalConsumer(services.eval_queue, services.evaluator, services.backend.evals, ops.visibility_timeout_s)
        loops.append(("evaluaciones", evals.poll, IDLE_WAIT_S * 2))
        if not arguments.no_scheduler:
            scheduler = EvalScheduler(services.backend.evals, services.evaluator, services.eval_queue)
            loops.append(("programador", lambda: (scheduler.tick(), None)[1], ops.scheduler_interval_s))

    threads = [threading.Thread(target=_loop, args=(name, stop, step, idle), name=name, daemon=True)
               for name, step, idle in loops]
    for thread in threads:
        thread.start()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    while not stop.is_set():
        stop.wait(1)
    for thread in threads:
        thread.join(timeout=10)


if __name__ == "__main__":
    main()
