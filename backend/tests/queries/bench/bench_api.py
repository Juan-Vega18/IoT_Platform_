"""Banco de rendimiento de la API de consultas sobre la BD sembrada por seed_bench.py.

Ejecuta la API real (ASGI en proceso, sin red) contra PostgreSQL con el rol
``iot_api`` y mide la latencia de cada endpoint (p50/p95/máx) y el rendimiento con
peticiones concurrentes. Escribe un informe JSON y una tabla Markdown.

    python bench_api.py --dsn postgresql://iot_test@127.0.0.1:55432/iot_bench \
        --label con-indices --out resultados/
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import psycopg
from fastapi import FastAPI
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from app.queries import deps  # noqa: E402
from app.queries.router import router  # noqa: E402

HOT = "bench-node-000"
NODE = "bench-node-003"  # 500 000 observaciones, mismo tenant (bench-t1)


@dataclass
class BenchUser:
    user_id: int
    is_platform_admin: bool = False


def make_app(dsn: str, user: BenchUser) -> FastAPI:
    engine = create_async_engine(
        "postgresql+psycopg://" + dsn.split("://", 1)[1], pool_size=16, max_overflow=16
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _as_api(dbapi_conn: Any, _: Any) -> None:
        with dbapi_conn.cursor() as cur:
            cur.execute("SET ROLE iot_api")
        dbapi_conn.commit()

    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def get_db() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    async def get_user() -> BenchUser:
        return user

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[deps.get_db] = get_db
    app.dependency_overrides[deps.get_current_user] = get_user
    return app


def cases(raw_id: int, mid_cursor_from: str) -> list[tuple[str, str]]:
    n = f"/api/v1/nodes/{HOT}"
    day = "from=2026-01-15T00:00:00Z&to=2026-01-16T00:00:00Z"
    week = "from=2026-01-12T00:00:00Z&to=2026-01-19T00:00:00Z"
    return [
        ("observaciones: 1.ª página (server, desc, 100)", f"{n}/observations"),
        (
            "observaciones: página en mitad del rango (asc, 1000)",
            f"{n}/observations?order=asc&limit=1000&from={mid_cursor_from}",
        ),
        (
            "observaciones: eje device, 1 día, 1000",
            f"{n}/observations?time_basis=device&limit=1000&{day}",
        ),
        (
            "observaciones: eje sequence, boot 3, 1000",
            f"{n}/observations?time_basis=sequence&boot_counter=3&from_sequence=300000&limit=1000",
        ),
        ("observaciones: sin data, 1000", f"{n}/observations?include_data=false&limit=1000"),
        ("series: 1 día (86 400 → 4 000 pts)", f"{n}/series?field=temperature_c&{day}"),
        ("series: 1 semana (604 800 → 4 000 pts)", f"{n}/series?field=temperature_c&{week}"),
        (
            "agregados: 1 h × 1 semana",
            f"{n}/aggregates?field=temperature_c&window_seconds=3600&{week}",
        ),
        ("agregados: 1 min × 1 día", f"{n}/aggregates?field=temperature_c&window_seconds=60&{day}"),
        ("integridad: nodo de 3 M obs (5 arranques)", f"{n}/integrity"),
        ("integridad: nodo de 500 k obs", f"/api/v1/nodes/{NODE}/integrity"),
        ("huecos: 1.ª página", f"{n}/gaps"),
        (
            "recepciones: IDENTITY_CONFLICT del nodo",
            f"/api/v1/raw-messages?node_id={HOT}&classification=IDENTITY_CONFLICT",
        ),
        (
            "recepciones: DUPLICATED del nodo, 1000",
            f"/api/v1/raw-messages?node_id={HOT}&classification=DUPLICATED&limit=1000",
        ),
        ("recepciones: tenant completo, 1.ª página", "/api/v1/raw-messages"),
        ("recepciones: rechazos del tenant", "/api/v1/raw-messages?validation_status=REJECTED"),
        ("crudo: detalle + SHA-256 recalculado", f"/api/v1/raw-messages/{raw_id}"),
        ("crudo: bytes exactos", f"/api/v1/raw-messages/{raw_id}/payload"),
        ("auditoría: tenant completo", "/api/v1/audit-events"),
        ("auditoría: CRITICAL del nodo", f"/api/v1/audit-events?node_id={HOT}&severity=CRITICAL"),
        ("observación: detalle con recepciones", "/api/v1/observations/{obs_id}"),
        ("exportar CSV: 1 día (86 400 filas)", f"{n}/export?format=csv&{day}"),
        ("exportar Parquet: 1 día", f"{n}/export?format=parquet&fields=temperature_c&{day}"),
        ("exportar CSV: 1 semana (604 800 filas)", f"{n}/export?format=csv&{week}"),
    ]


async def run(dsn: str, repeat: int, concurrency: int) -> dict[str, Any]:
    with psycopg.connect(dsn) as conn:
        uid = conn.execute(
            "SELECT user_id FROM users WHERE email = 'bench1@bench.test'"
        ).fetchone()[0]
        raw_id = conn.execute(
            "SELECT raw_message_id FROM raw_messages WHERE node_id = %s "
            "AND classification = 'DUPLICATED' LIMIT 1",
            (HOT,),
        ).fetchone()[0]
        obs_id = conn.execute(
            "SELECT observation_id FROM raw_messages WHERE raw_message_id = %s", (raw_id,)
        ).fetchone()[0]
        sizes = conn.execute(
            """
            SELECT (SELECT count(*) FROM observations), (SELECT count(*) FROM raw_messages),
                   (SELECT count(*) FROM audit_events),
                   pg_size_pretty(pg_database_size(current_database()))
            """
        ).fetchone()
    app = make_app(dsn, BenchUser(uid))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    out: dict[str, Any] = {
        "dataset": {
            "observations": sizes[0],
            "raw_messages": sizes[1],
            "audit_events": sizes[2],
            "db_size": sizes[3],
        },
        "cases": [],
    }
    async with httpx.AsyncClient(
        transport=transport, base_url="http://bench", timeout=600
    ) as client:
        for name, url in cases(raw_id, "2026-02-01T00:00:00Z"):
            url = url.replace("{obs_id}", str(obs_id))
            times = []
            size = 0
            status = None
            for i in range(repeat + 1):
                t0 = time.perf_counter()
                r = await client.get(url)
                dt = (time.perf_counter() - t0) * 1000
                status = r.status_code
                size = len(r.content)
                if i:  # la primera es de calentamiento
                    times.append(dt)
                if status >= 500:  # p. ej. statement_timeout (30 s): no repetir
                    times.append(dt)
                    break
            times.sort()
            rec = {
                "case": name,
                "url": url,
                "status": status,
                "bytes": size,
                "p50_ms": round(statistics.median(times), 1),
                "p95_ms": round(times[min(len(times) - 1, int(0.95 * len(times)))], 1),
                "max_ms": round(times[-1], 1),
            }
            print(json.dumps(rec, ensure_ascii=False), flush=True)
            out["cases"].append(rec)

        if concurrency <= 0:
            out["concurrency"] = None
            return out
        # Rendimiento concurrente: primera página de observaciones de nodos distintos.
        urls = [f"/api/v1/nodes/bench-node-{i:03d}/observations" for i in range(0, 24, 3)]
        n_req = concurrency * 20
        sem = asyncio.Semaphore(concurrency)
        lat: list[float] = []

        async def one(u: str) -> None:
            async with sem:
                t0 = time.perf_counter()
                await client.get(u)
                lat.append((time.perf_counter() - t0) * 1000)

        t0 = time.perf_counter()
        await asyncio.gather(*(one(urls[i % len(urls)]) for i in range(n_req)))
        wall = time.perf_counter() - t0
        lat.sort()
        out["concurrency"] = {
            "concurrency": concurrency,
            "requests": n_req,
            "req_per_s": round(n_req / wall, 1),
            "p50_ms": round(statistics.median(lat), 1),
            "p95_ms": round(lat[int(0.95 * len(lat))], 1),
        }
        print(json.dumps(out["concurrency"]), flush=True)
    return out


def to_markdown(label: str, res: dict[str, Any]) -> str:
    d = res["dataset"]
    lines = [
        f"### {label}",
        "",
        f"Datos: {d['observations']:,} observaciones, {d['raw_messages']:,} recepciones, "
        f"{d['audit_events']:,} eventos; BD {d['db_size']}.",
        "",
        "| Consulta | HTTP | p50 ms | p95 ms | máx ms | bytes |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for c in res["cases"]:
        lines.append(
            f"| {c['case']} | {c['status']} | {c['p50_ms']} | {c['p95_ms']} | "
            f"{c['max_ms']} | {c['bytes']:,} |"
        )
    cc = res["concurrency"]
    if cc is None:
        return "\n".join(lines) + "\n"
    lines += [
        "",
        f"Concurrencia {cc['concurrency']}: {cc['req_per_s']} peticiones/s "
        f"(p50 {cc['p50_ms']} ms, p95 {cc['p95_ms']} ms) sobre la 1.ª página de "
        "observaciones de 8 nodos.",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--concurrency", type=int, default=16)
    ap.add_argument("--out", type=Path, default=Path("resultados"))
    args = ap.parse_args()
    res = asyncio.run(run(args.dsn, args.repeat, args.concurrency))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{args.label}.json").write_text(json.dumps(res, indent=2, ensure_ascii=False))
    (args.out / f"{args.label}.md").write_text(to_markdown(args.label, res))


if __name__ == "__main__":
    main()
