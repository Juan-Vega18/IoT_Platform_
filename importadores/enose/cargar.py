"""Carga las recepciones reales de E-NOSE en la plataforma por el mismo camino del worker.

1. (Opcional) Da de alta, **por la API**, el tenant ``enose-fase2`` y los nodos
   ``node-001`` … ``node-005`` con el tipo ``enose-v2`` v2, como lo haría un operador.
2. Convierte cada recepción al contrato v1 (``enose_legado.convertir``) y la entrega, en el
   orden en que la recibió el servidor E-NOSE, a ``IngestRepository.handle`` del worker:
   misma validación, misma huella JCS, misma clasificación (NEW / DUPLICATED / GAP /
   OUT_OF_ORDER / IDENTITY_CONFLICT) y misma auditoría que un mensaje MQTT real.
   ``server_received_at`` es el instante en que E-NOSE recibió el mensaje, no el de la carga;
   ``receiver_id = importador-enose`` y ``broker_id = hivemq-cloud-enose-fase2`` dejan claro
   en ``raw_messages`` de dónde viene cada fila.
3. Es reanudable e idempotente: salta los mensajes cuyo SHA-256 ya está en ``raw_messages``
   para este receptor. Volver a ejecutarlo no crea duplicados artificiales.

    DATABASE_URL=postgresql://iot_worker_demo:...@127.0.0.1:5432/iot_demo \\
    IOT_API_URL=http://127.0.0.1:8000/api/v1 IMPORT_EMAIL=... IMPORT_PASSWORD=... \\
    python cargar.py --datos muestra/enose-muestra.jsonl.gz

Necesita el paquete del worker instalado (``pip install ./worker``).
"""

from __future__ import annotations

import argparse
import gzip
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path
from typing import Any

import psycopg

from worker.mqtt.types import ReceivedMessage
from worker.persistence.registry_pg import PgRegistry
from worker.persistence.repository import IngestRepository

sys.path.insert(0, str(Path(__file__).resolve().parent))
from enose_legado.convertir import (  # noqa: E402
    BROKER_ID,
    DEVICE_TYPE_ID,
    DEVICE_TYPE_VERSION,
    RECEIVER_ID,
    TENANT_POR_DEFECTO,
    MensajeV1,
    convertir,
)

log = logging.getLogger("enose")

ALIAS = "{alias} · E-NOSE Fase II (datos reales)"


def leer(ruta: Path) -> Iterator[dict[str, Any]]:
    abrir = gzip.open if ruta.suffix == ".gz" else open
    with abrir(ruta, "rt", encoding="utf-8") as f:
        for linea in f:
            if linea.strip():
                yield json.loads(linea)


# ----------------------------------------------------------------------------- API
class Api:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.token: str | None = None

    def call(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        ok: tuple[int, ...] = (200, 201, 204),
    ) -> tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"{self.base}{path}", data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=15) as res:
                raw = res.read()
                return res.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            if exc.code in ok:
                return exc.code, None
            detalle = exc.read().decode(errors="replace")
            raise RuntimeError(f"{method} {path} → {exc.code}: {detalle}") from None

    def esperar(self, segundos: int = 180) -> None:
        for _ in range(segundos):
            try:
                self.call("GET", "/health")
                return
            except (OSError, RuntimeError):
                time.sleep(1)
        raise SystemExit(f"La API no respondió en {segundos} s")


def registrar(api: Api, tenant: str, nodos: dict[str, str | None], email: str, clave: str) -> None:
    _, sesion = api.call("POST", "/auth/login", {"email": email, "password": clave})
    api.token = sesion["access_token"]
    status, _ = api.call(
        "POST",
        "/tenants",
        {
            "tenant_id": tenant,
            "name": "E-NOSE Fase II (datos reales)",
            "owner_user_id": sesion["user"]["user_id"],
        },
        ok=(201, 409),
    )
    log.info("tenant %s: %s", tenant, "creado" if status == 201 else "ya existía")
    for node_id, alias in sorted(nodos.items()):
        status, _ = api.call(
            "POST",
            f"/tenants/{tenant}/nodes",
            {
                "node_id": node_id,
                "alias": ALIAS.format(alias=alias or node_id),
                "device_type_id": DEVICE_TYPE_ID,
                "device_type_version": DEVICE_TYPE_VERSION,
            },
            ok=(201, 409),
        )
        log.info("nodo %s: %s", node_id, "registrado" if status == 201 else "ya existía")


# ----------------------------------------------------------------------------- carga
def ya_cargados(dsn: str) -> set[bytes]:
    with psycopg.connect(dsn) as conn:
        filas = conn.execute(
            "SELECT payload_sha256 FROM raw_messages WHERE receiver_id = %s", (RECEIVER_ID,)
        ).fetchall()
    return {bytes(f[0]) for f in filas}


def cargar(dsn: str, mensajes: list[MensajeV1]) -> dict[str, int]:
    previos = ya_cargados(dsn)
    repo = IngestRepository(
        dsn, PgRegistry(lambda: psycopg.connect(dsn)), receiver_id=RECEIVER_ID, broker_id=BROKER_ID
    )
    cuenta = {"cargados": 0, "saltados": 0}
    inicio = time.monotonic()
    try:
        for i, m in enumerate(mensajes, 1):
            if sha256(m.payload).digest() in previos:
                cuenta["saltados"] += 1
                continue
            repo.handle(
                ReceivedMessage(
                    topic=m.topic,
                    payload=m.payload,
                    qos=1,
                    retain=False,
                    dup=False,
                    mid=0,
                    server_received_at=m.server_received_at,
                    receiver_id=RECEIVER_ID,
                    broker_id=BROKER_ID,
                )
            )
            cuenta["cargados"] += 1
            if i % 2000 == 0:
                log.info(
                    "%d / %d (%.0f msg/s)",
                    i,
                    len(mensajes),
                    cuenta["cargados"] / max(time.monotonic() - inicio, 1e-6),
                )
    finally:
        repo.close()
    return cuenta


def resumen(dsn: str, legado: Counter[tuple[str, str]]) -> str:
    with psycopg.connect(dsn) as conn:
        filas = conn.execute(
            """SELECT node_id, coalesce(classification, rejection_code), count(*)
               FROM raw_messages WHERE receiver_id = %s GROUP BY 1, 2 ORDER BY 1, 2""",
            (RECEIVER_ID,),
        ).fetchall()
    nuevo: Counter[tuple[str, str]] = Counter({(n, c): k for n, c, k in filas})
    lineas = ["Clasificación E-NOSE (legado) → plataforma v1", ""]
    for nodo in sorted({n for n, _ in legado} | {n for n, _ in nuevo}):
        a = ", ".join(f"{e}={k}" for (n, e), k in sorted(legado.items()) if n == nodo)
        b = ", ".join(f"{e}={k}" for (n, e), k in sorted(nuevo.items()) if n == nodo)
        lineas.append(f"  {nodo}: legado [{a}]  →  v1 [{b}]")
    return "\n".join(lineas)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--datos", type=Path, required=True, help="JSONL(.gz) de exportar_legado.py")
    p.add_argument("--tenant", default=TENANT_POR_DEFECTO)
    p.add_argument(
        "--sin-registro", action="store_true", help="no dar de alta tenant ni nodos (ya existen)"
    )
    a = p.parse_args()

    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise SystemExit("Falta DATABASE_URL (login miembro de iot_worker, nunca el superusuario)")

    filas = list(leer(a.datos))
    mensajes = [convertir(f, a.tenant) for f in filas]
    legado = Counter((f["node_id"], f["ingestion_status"]) for f in filas)
    log.info("%d recepciones leídas de %s", len(mensajes), a.datos)

    if not a.sin_registro:
        api = Api(os.environ.get("IOT_API_URL", "http://127.0.0.1:8000/api/v1"))
        api.esperar()
        nodos = {m.node_id: m.alias for m in mensajes}
        registrar(api, a.tenant, nodos, os.environ["IMPORT_EMAIL"], os.environ["IMPORT_PASSWORD"])

    cuenta = cargar(dsn, mensajes)
    log.info("cargados %d, ya estaban %d", cuenta["cargados"], cuenta["saltados"])
    print(resumen(dsn, legado))
    return 0


if __name__ == "__main__":
    sys.exit(main())
