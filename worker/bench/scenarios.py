"""Escenarios del banco. Reproducen T1-T5 del paper E-NOSE y añaden fallos nuevos.

| Escenario            | Equivalente en el paper                        |
|----------------------|-----------------------------------------------|
| sustained            | T1: línea base LIVE multinodo                  |
| node-offline         | T2: un nodo sin red N minutos                  |
| all-nodes-offline    | T3: los N nodos sin red N minutos              |
| node-reboot-offline  | T4: corte de energía con backlog acumulado     |
| worker-down          | T5: backend parado con el broker activo        |
| db-down              | nuevo: PostgreSQL congelado                    |
| broker-down          | nuevo: broker parado de forma ordenada         |
| broker-crash         | nuevo: broker matado con SIGKILL               |
| two-replicas         | nuevo: dos réplicas con $share, una muere      |
| burst                | nuevo: ráfaga de backlog de todos a la vez     |
| classification       | nuevo: inyecta DUPLICATED, GAP, OUT_OF_ORDER,  |
|                      | IDENTITY_CONFLICT y reinicios conocidos        |
| saturation           | nuevo: carga ofrecida > capacidad; mide msg/s  |
|                      | por réplica (--replicas 1 o 2)                 |
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg

from bench.infra import BenchStack, WorkerProcess
from bench.report import build_report
from bench.simulator import Fleet

logger = logging.getLogger("bench")


@dataclass
class Params:
    nodes: int = 3
    rate_hz: float = 2.0
    outage_seconds: float = 15.0
    warmup_seconds: float = 5.0
    tail_seconds: float = 5.0
    duration_seconds: float = 30.0  # solo sustained
    duplicate_rate: float = 0.0
    replicas: int = 1
    seed: int = 1
    drain_timeout: float = 600.0
    subscription_mode: str = "exclusive"  # ADR-008; "shared" reproduce el worker anterior


@dataclass
class Context:
    stack: BenchStack
    fleet: Fleet
    workers: list[WorkerProcess]
    params: Params
    run_dir: Path
    tenant: str
    timeline: list[dict[str, Any]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def mark(self, event: str, **details: Any) -> float:
        now = time.time()
        self.timeline.append({"at": now, "event": event, **details})
        logger.info("%s %s", event, details or "")
        return now

    def new_worker(self, client_id: str) -> WorkerProcess:
        worker = WorkerProcess(self.stack, self.tenant, client_id,
                               self.run_dir / f"{client_id}.log",
                               self.params.subscription_mode)
        self.workers.append(worker)
        return worker


Body = Callable[[Context], None]


def _sleep(seconds: float) -> None:
    time.sleep(max(0.0, seconds))


def sustained(ctx: Context) -> None:
    _sleep(ctx.params.duration_seconds)


def node_offline(ctx: Context) -> None:
    p = ctx.params
    node = next(iter(ctx.fleet.nodes))
    _sleep(p.warmup_seconds)
    ctx.mark("node_offline", node=node)
    ctx.fleet.set_online(False, [node])
    _sleep(p.outage_seconds)
    ctx.mark("node_online", node=node)
    ctx.fleet.set_online(True, [node])
    _sleep(p.tail_seconds)


def all_nodes_offline(ctx: Context) -> None:
    p = ctx.params
    _sleep(p.warmup_seconds)
    ctx.mark("all_nodes_offline")
    ctx.fleet.set_online(False)
    _sleep(p.outage_seconds)
    ctx.mark("all_nodes_online")
    ctx.fleet.set_online(True)
    _sleep(p.tail_seconds)


def node_reboot_offline(ctx: Context) -> None:
    p = ctx.params
    nodes = list(ctx.fleet.nodes)
    offline_node, online_node = nodes[0], nodes[-1]
    _sleep(p.warmup_seconds)
    ctx.mark("node_offline", node=offline_node)
    ctx.fleet.set_online(False, [offline_node])
    _sleep(p.outage_seconds / 2)
    ctx.mark("power_cut_offline", node=offline_node)
    ctx.fleet.nodes[offline_node].reboot()
    ctx.fleet.set_online(False, [offline_node])
    ctx.mark("power_cut_online", node=online_node)
    ctx.fleet.nodes[online_node].reboot()
    _sleep(p.outage_seconds / 2)
    ctx.mark("node_online", node=offline_node)
    ctx.fleet.set_online(True, [offline_node])
    _sleep(p.tail_seconds)


def worker_down(ctx: Context) -> None:
    p = ctx.params
    _sleep(p.warmup_seconds)
    ctx.mark("worker_sigkill")
    ctx.workers[0].kill()
    _sleep(p.outage_seconds)
    ctx.mark("worker_restart")
    ctx.workers[0].start()
    _sleep(p.tail_seconds)


def db_down(ctx: Context) -> None:
    p = ctx.params
    _sleep(p.warmup_seconds)
    ctx.stack.pause_postgres()
    t0 = ctx.mark("postgres_paused")
    try:
        _sleep(p.outage_seconds)
    finally:
        t1 = ctx.mark("postgres_unpausing")
        ctx.stack.unpause_postgres()
    # El congelado es efectivo tras volver 'pause'; medio segundo de margen.
    ctx.meta["persisted_window"] = (t0 + 0.5, t1)
    ctx.meta["extra_checks"] = {"worker_survived_db_outage": ctx.workers[0].alive}
    _sleep(p.tail_seconds)


def broker_down(ctx: Context) -> None:
    p = ctx.params
    _sleep(p.warmup_seconds)
    ctx.mark("broker_stop")
    ctx.stack.stop_broker()
    _sleep(p.outage_seconds)
    ctx.mark("broker_start")
    ctx.stack.start_broker()
    _sleep(p.tail_seconds)
    ctx.meta["extra_checks"] = {"worker_survived_broker_outage": ctx.workers[0].alive}


def broker_crash(ctx: Context) -> None:
    p = ctx.params
    _sleep(p.warmup_seconds)
    ctx.mark("broker_sigkill")
    ctx.stack.kill_broker()
    _sleep(p.outage_seconds)
    ctx.mark("broker_start")
    ctx.stack.start_broker()
    _sleep(p.tail_seconds)
    ctx.meta["extra_checks"] = {"worker_survived_broker_outage": ctx.workers[0].alive}


def two_replicas(ctx: Context) -> None:
    p = ctx.params
    second = ctx.workers[1] if len(ctx.workers) > 1 else ctx.new_worker("bench-worker-2")
    if not second.alive:
        second.start()
    _sleep(p.warmup_seconds)
    ctx.mark("replica1_sigkill")
    ctx.workers[0].kill()
    _sleep(p.outage_seconds)
    ctx.mark("replica1_restart")
    ctx.workers[0].start()
    _sleep(p.tail_seconds)
    ctx.meta["extra_checks"] = {"replica2_alive": second.alive}


def burst(ctx: Context) -> None:
    """Todos los nodos acumulan y vuelven a la vez: ráfaga de backlog."""
    all_nodes_offline(ctx)


def classification(ctx: Context) -> None:
    p = ctx.params
    nodes = list(ctx.fleet.nodes.values())
    _sleep(p.warmup_seconds)
    skipped = []
    for node in nodes:
        skipped.append(node.inject_skip())  # el siguiente LIVE llega como GAP
    ctx.mark("skips_injected", count=len(skipped))
    _sleep(2)
    conflicts = [c for c in (node.inject_conflict() for node in nodes) if c is not None]
    ctx.mark("conflicts_injected", count=len(conflicts))
    _sleep(2)
    for node, identity in zip(nodes, skipped, strict=True):
        node.send_late(identity)  # llega como OUT_OF_ORDER
    ctx.mark("late_samples_sent")
    _sleep(2)
    ctx.mark("reboot", node=nodes[0].cfg.node_id)
    nodes[0].reboot()
    _sleep(p.tail_seconds)
    ctx.meta["injected"] = {
        "identity_conflicts": len(conflicts),
        "skips": len(skipped),
        "late": len(skipped),
        "reboots": 1,
    }


SCENARIOS: dict[str, Body] = {
    "sustained": sustained,
    "node-offline": node_offline,
    "all-nodes-offline": all_nodes_offline,
    "node-reboot-offline": node_reboot_offline,
    "worker-down": worker_down,
    "db-down": db_down,
    "broker-down": broker_down,
    "broker-crash": broker_crash,
    "two-replicas": two_replicas,
    "burst": burst,
    "classification": classification,
    "saturation": sustained,
}

PAPER_EQUIVALENT = {
    "sustained": "T1", "node-offline": "T2", "all-nodes-offline": "T3",
    "node-reboot-offline": "T4", "worker-down": "T5",
}


def _wait_settled(database_url: str, nodes: list[str], expected: int, timeout: float,
                  quiet: float = 60.0) -> int:
    """Espera a que el worker guarde todo y deje de recibir mensajes.

    Si faltan observaciones, se rinde tras ``quiet`` segundos sin mensajes nuevos
    (más que el backoff máximo de reconexión del worker, 30 s): lo que falte
    entonces se informa como perdido.
    """
    deadline = time.monotonic() + timeout
    last, stable_since = -1, time.monotonic()
    while time.monotonic() < deadline:
        with psycopg.connect(database_url, connect_timeout=3) as conn:
            row = conn.execute(
                """SELECT (SELECT count(*) FROM observations WHERE node_id = ANY(%s)),
                          (SELECT count(*) FROM raw_messages WHERE node_id = ANY(%s))""",
                (nodes, nodes),
            ).fetchone()
        assert row is not None
        stored, raw = int(row[0]), int(row[1])
        if raw != last:
            last, stable_since = raw, time.monotonic()
        if stored >= expected and time.monotonic() - stable_since > 3:
            return stored
        if time.monotonic() - stable_since > quiet:
            return stored
        time.sleep(0.5)
    return -1


def run(name: str, params: Params, out: Path | None = None,
        artifacts_dir: Path | None = None) -> dict[str, Any]:
    body = SCENARIOS[name]
    run_id = uuid.uuid4().hex[:8]
    tenant = f"bench-{run_id}"
    node_ids = [f"{tenant}-n{i:03d}" for i in range(params.nodes)]
    run_dir = (artifacts_dir or Path("bench/runs")) / f"{name}-{run_id}"
    run_dir.mkdir(parents=True, exist_ok=True)
    stack = BenchStack(run_id, run_dir)
    started = time.time()
    fleet: Fleet | None = None
    ctx: Context | None = None
    try:
        stack.up()
        stack.migrate_and_seed(tenant, node_ids)
        fleet = Fleet(tenant, node_ids, "127.0.0.1", stack.mqtt_port, params.rate_hz,
                      run_dir / "nodes", params.duplicate_rate, params.seed)
        ctx = Context(stack, fleet, [], params, run_dir, tenant)
        for i in range(max(1, params.replicas)):
            ctx.new_worker(f"bench-worker-{i + 1}").start()
        fleet.start()
        if not fleet.wait_connected():
            raise RuntimeError("Los nodos no se conectaron al broker")
        ctx.mark("scenario_start", scenario=name)
        body(ctx)
        fleet.pause_sampling()
        ctx.mark("sampling_stopped")
        drained = fleet.drain(params.drain_timeout)
        ctx.mark("nodes_drained", ok=drained)
        records = fleet.records()
        settled = _wait_settled(stack.database_url, node_ids, len(records),
                                timeout=params.drain_timeout)
        ctx.mark("db_settled", stored=settled)
        fleet.write_jsonl(run_dir / "samples.jsonl")
        meta: dict[str, Any] = {
            "scenario": name,
            "paper_equivalent": PAPER_EQUIVALENT.get(name),
            "params": asdict(params),
            "started_at": datetime.fromtimestamp(started, UTC).isoformat(),
            "duration_s": round(time.time() - started, 1),
            "nodes_drained": drained,
            "node_reboots": sum(n.reboots for n in fleet),
            "duplicates_injected": sum(n.duplicates_injected for n in fleet),
            "worker_starts": sum(w.starts for w in ctx.workers),
            "offered_msg_s": round(len(fleet.nodes) * params.rate_hz, 2),
            "timeline": ctx.timeline,
            **ctx.meta,
        }
        extra = dict(meta.get("extra_checks", {}))
        extra["nodes_drained"] = drained
        if name == "classification":
            injected = meta["injected"]
            extra["injected_conflicts_seen"] = injected["identity_conflicts"] > 0
        meta["extra_checks"] = extra
        report = build_report(stack.database_url, tenant, records, meta)
        if name == "classification":
            raw = report["raw_classifications"]
            report["checks"]["gap_detected"] = raw.get("GAP", 0) >= meta["injected"]["skips"]
            report["checks"]["out_of_order_detected"] = (
                raw.get("OUT_OF_ORDER", 0) >= meta["injected"]["late"])
            report["checks"]["conflicts_equal_injected"] = (
                report["identity_conflicts"] == meta["injected"]["identity_conflicts"])
            # Los huecos de GAP se rellenan con el OUT_OF_ORDER: no deben quedar.
            report["verdict"] = "PASS" if all(report["checks"].values()) else "FAIL"
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        return report
    finally:
        if fleet is not None:
            fleet.stop()
        if ctx is not None:
            for worker in ctx.workers:
                worker.kill()
        stack.down()
