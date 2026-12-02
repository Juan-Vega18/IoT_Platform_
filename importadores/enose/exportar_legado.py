"""Exporta las recepciones del PostgreSQL de E-NOSE a un JSONL.gz seudonimizado.

Lee ``message_instances`` (una fila por mensaje MQTT recibido, incluidos duplicados, huecos
y fuera de orden) en el orden en que el servidor E-NOSE los recibió, sustituye los datos de
red personales por seudónimos (``enose_legado.redaccion``) y escribe una línea JSON por
recepción. Solo lee: abre la base en una transacción READ ONLY.

    python exportar_legado.py --dsn postgresql://postgres:x@127.0.0.1:55432/enose \\
        --salida datos/enose-completo.jsonl.gz

    # Muestra representativa (arranques completos, para no partir la secuencia):
    python exportar_legado.py --dsn ... --salida muestra/enose-muestra.jsonl.gz --muestra

El ``payload_sha256`` de cada línea es el SHA-256 del texto ``payload::text`` en el
PostgreSQL original, **antes** de seudonimizar: permite comprobar contra la copia de
seguridad que la línea viene de esa recepción exacta sin publicar el dato personal.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
from datetime import UTC
from pathlib import Path
from typing import Any

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from enose_legado import IMPORTER_VERSION  # noqa: E402
from enose_legado.redaccion import Seudonimizador, contiene_dato_sensible  # noqa: E402

CONSULTA = """
SELECT id, node_id, boot_counter, sample_sequence, device_timestamp, server_received_at,
       topic, payload::text, ingestion_status, canonical_measurement_id, details
FROM message_instances
ORDER BY id
"""

# Arranques completos que forman la muestra del repositorio. Se eligen para que la demo
# muestre, con datos reales, cada clasificación: los 5 nodos, el arranque 0 de node-001
# con 106 conflictos de identidad que E-NOSE contó como duplicados, huecos de secuencia,
# el único fuera de orden, reenvíos de backlog y arranques sin NTP.
MUESTRA_NODOS_COMPLETOS = {"node-002", "node-003", "node-004", "node-005"}


def _boots_muestra_node001(filas: list[dict[str, Any]]) -> set[int]:
    por_boot: dict[int, dict[str, int]] = {}
    for f in filas:
        if f["node_id"] != "node-001":
            continue
        c = por_boot.setdefault(f["boot_counter"], {})
        c[f["ingestion_status"]] = c.get(f["ingestion_status"], 0) + 1
        c["total"] = c.get("total", 0) + 1
    elegidos = {0}
    elegidos |= {b for b, c in por_boot.items() if c.get("out_of_order")}
    con_hueco = sorted(b for b, c in por_boot.items() if c.get("sequence_gap"))
    elegidos |= set(con_hueco[:3])
    con_backlog_dup = sorted(
        (b for b, c in por_boot.items() if c.get("duplicated") and c["total"] < 400),
        key=lambda b: -por_boot[b]["duplicated"],
    )
    elegidos |= set(con_backlog_dup[:3])
    return elegidos


def _iso(valor: Any) -> str | None:
    return None if valor is None else valor.astimezone(UTC).isoformat()


def exportar(dsn: str, salida: Path, muestra: bool) -> dict[str, Any]:
    seud = Seudonimizador()
    filas: list[dict[str, Any]] = []
    with psycopg.connect(dsn) as conn:
        conn.read_only = True
        with conn.cursor() as cur:
            cur.execute(CONSULTA)
            for row in cur:
                (lid, node, boot, seq, dev_ts, recv, topic, texto, status, canon, det) = row
                original = json.loads(texto)
                limpio, rutas = seud.aplicar(original)
                if contiene_dato_sensible(limpio):
                    raise SystemExit(f"message_instances.id={lid}: quedó un dato sensible")
                filas.append(
                    {
                        "legacy_id": lid,
                        "node_id": node,
                        "boot_counter": boot,
                        "sample_sequence": seq,
                        "device_timestamp": _iso(dev_ts),
                        "server_received_at": _iso(recv),
                        "topic": topic,
                        "ingestion_status": status,
                        "canonical_measurement_id": canon,
                        "details": det,
                        "payload_sha256": hashlib.sha256(texto.encode("utf-8")).hexdigest(),
                        "redacted_paths": rutas,
                        "payload": limpio,
                    }
                )
    if muestra:
        boots = _boots_muestra_node001(filas)
        filas = [
            f
            for f in filas
            if f["node_id"] in MUESTRA_NODOS_COMPLETOS
            or (f["node_id"] == "node-001" and f["boot_counter"] in boots)
        ]
    salida.parent.mkdir(parents=True, exist_ok=True)
    # mtime=0 y orden fijo: el mismo origen produce exactamente los mismos bytes.
    with (
        salida.open("wb") as bruto,
        gzip.GzipFile(filename="", mode="wb", fileobj=bruto, mtime=0, compresslevel=9) as gz,
    ):
        for f in filas:
            linea = json.dumps(f, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
            gz.write(linea.encode("utf-8") + b"\n")
    conteo: dict[str, dict[str, int]] = {}
    for f in filas:
        c = conteo.setdefault(f["node_id"], {})
        c[f["ingestion_status"]] = c.get(f["ingestion_status"], 0) + 1
    return {
        "archivo": salida.name,
        "sha256": hashlib.sha256(salida.read_bytes()).hexdigest(),
        "importador": IMPORTER_VERSION,
        "origen": "PostgreSQL E-NOSE Fase II, tabla message_instances",
        "muestra": muestra,
        "recepciones": len(filas),
        "arranques_node_001": sorted(
            {f["boot_counter"] for f in filas if f["node_id"] == "node-001"}
        ),
        "por_nodo_y_estado_legado": dict(sorted(conteo.items())),
        "seudonimizado": "connectivity.wifi.{ssid,bssid,mac,ip}",
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--dsn", required=True, help="PostgreSQL con la copia restaurada de E-NOSE")
    p.add_argument("--salida", required=True, type=Path)
    p.add_argument("--muestra", action="store_true", help="solo los arranques de la muestra")
    p.add_argument("--manifiesto", type=Path, help="escribe el resumen en este JSON")
    a = p.parse_args()
    resumen = exportar(a.dsn, a.salida, a.muestra)
    texto = json.dumps(resumen, ensure_ascii=False, indent=2) + "\n"
    if a.manifiesto:
        a.manifiesto.write_text(texto, encoding="utf-8")
    print(texto, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
