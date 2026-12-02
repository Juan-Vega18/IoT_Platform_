"""Siembra masiva de evidencia sintética para el banco de rendimiento de la API.

SOLO PARA BANCOS DE PRUEBA, nunca contra una BD real: para cargar decenas de
millones de filas rápido usa ``session_replication_role = replica`` (desactiva
triggers de inmutabilidad y FKs durante la carga; exige superusuario). La
coherencia la garantiza la propia generación:

- observación canónica con ``raw_message_id = observation_id`` y FKs válidas,
- ~0,1 % de secuencias que faltan (huecos), ~0,1 % OUT_OF_ORDER/BACKLOG,
- ~1 % de recepciones DUPLICATED, ~0,01 % IDENTITY_CONFLICT, ~0,1 % rechazos,
- 90 % NTP, 5 % ESTIMATED, 5 % sin reloj (NO_DEVICE_TIME),
- eventos de auditoría de huecos, conflictos y caídas del receptor.

Uso:
    python seed_bench.py --dsn postgresql://iot_test@127.0.0.1:55432/iot_bench \
        --nodes 24 --obs-per-node 500000 --hot-node-obs 3000000 --jobs 4
"""

from __future__ import annotations

import argparse
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg

BOOTS = 5
NODE_STRIDE = 10_000_000  # ids por nodo
BOOT_STRIDE = 2_000_000  # ids por arranque
EXTRA_BASE = 1_000_000_000  # ids de recepciones no canónicas

CATALOG = """
SET session_replication_role = replica;
INSERT INTO tenants (tenant_id, name)
SELECT 'bench-t' || t, 'Bench ' || t FROM generate_series(1, 3) t ON CONFLICT DO NOTHING;
INSERT INTO device_types (device_type_id, version, data_schema, schema_sha256)
VALUES ('generic-env', 1,
        '{"type":"object","properties":{"temperature_c":{"type":["number","null"]},
          "relative_humidity_pct":{"type":["number","null"]},
          "pressure_pa":{"type":["number","null"]}}}',
        sha256('generic-env-v1'::bytea))
ON CONFLICT DO NOTHING;
INSERT INTO users (email, password_hash)
SELECT 'bench' || t || '@bench.test', 'x' FROM generate_series(1, 3) t ON CONFLICT DO NOTHING;
INSERT INTO tenant_members (tenant_id, user_id, role)
SELECT 'bench-t' || t, u.user_id, 'viewer' FROM generate_series(1, 3) t
JOIN users u ON u.email = 'bench' || t || '@bench.test' ON CONFLICT DO NOTHING;
"""

NODE_SQL = """
SET session_replication_role = replica;
SET synchronous_commit = off;
INSERT INTO nodes (node_id, tenant_id, device_type_id, device_type_version)
VALUES (%(node)s, %(tenant)s, 'generic-env', 1) ON CONFLICT DO NOTHING;

CREATE TEMP TABLE g ON COMMIT DROP AS
SELECT b AS boot, q AS seq,
       %(nidx)s::bigint * {node_stride} + b * {boot_stride} + q + 1 AS id,
       timestamptz '2026-01-01 00:00:00+00' + make_interval(days => b * 10)
         + make_interval(secs => q) AS received,
       hashint8(%(nidx)s::bigint * 7919 + b * 104729 + q) AS h
FROM generate_series(1, {boots}) b, generate_series(0, %(per_boot)s - 1) q;
DELETE FROM g WHERE abs(h) %% 1000 = 1;  -- huecos (~0,1 %%)

CREATE TEMP TABLE e ON COMMIT DROP AS
SELECT g.*,
       CASE WHEN abs(h) %% 20 = 3 THEN 'NONE'
            WHEN abs(h) %% 20 = 4 THEN 'ESTIMATED' ELSE 'NTP' END AS src,
       CASE WHEN abs(h) %% 1000 = 7 THEN 'OUT_OF_ORDER'
            WHEN abs(h) %% 1000 = 2 THEN 'GAP' ELSE 'NEW' END AS cls,
       received - make_interval(secs => (abs(h) %% 900) / 1000.0 + 0.05) AS dev,
       jsonb_build_object(
         'temperature_c', round((20 + 5 * sin(seq / 3600.0) + (abs(h) %% 100) / 100.0)::numeric, 3),
         'relative_humidity_pct', round((45 + 10 * cos(seq / 7200.0))::numeric, 2),
         'pressure_pa', 101325 + (abs(h) %% 500) - 250) AS data
FROM g;

CREATE TEMP TABLE p ON COMMIT DROP AS
SELECT e.*,
       convert_to(jsonb_build_object(
         'schema_version', '1.0', 'message_type', 'telemetry',
         'device_type', jsonb_build_object('id', 'generic-env', 'version', 1),
         'node', jsonb_build_object('id', %(node)s, 'boot_counter', boot, 'firmware', 'ref-1.0.0',
                                    'reset_reason', 'POWERON'),
         'sampling', jsonb_build_object('sample_sequence', seq, 'period_ms', 1000),
         'time', CASE WHEN src = 'NONE'
                      THEN jsonb_build_object('source', 'NONE', 'uptime_ms', seq * 1000)
                      ELSE jsonb_build_object('source', src, 'uptime_ms', seq * 1000,
                             'device_utc', to_char(dev AT TIME ZONE 'UTC',
                                                   'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                             'uncertainty_ms', CASE WHEN src = 'NTP' THEN 5 ELSE 250 END)
                 END,
         'delivery', jsonb_build_object('type', CASE WHEN cls = 'OUT_OF_ORDER'
                                                      THEN 'BACKLOG' ELSE 'LIVE' END),
         'data', data)::text, 'UTF8') AS payload
FROM e;

INSERT INTO raw_messages (raw_message_id, server_received_at, persisted_at, receiver_id,
    broker_id, topic, mqtt_qos, mqtt_retain, mqtt_dup, payload, payload_sha256, payload_size,
    validation_status, node_id, boot_counter, sample_sequence, classification, observation_id)
OVERRIDING SYSTEM VALUE
SELECT id, received, received + interval '3 ms', 'worker-' || (id %% 2), 'mosquitto-bench',
       'iot/v1/' || %(tenant)s || '/' || %(node)s || '/telemetry', 1, false, false,
       payload, sha256(payload), octet_length(payload), 'ACCEPTED', %(node)s, boot, seq, cls, id
FROM p;

INSERT INTO observations (observation_id, node_id, boot_counter, sample_sequence,
    first_raw_message_id, device_type_id, device_type_version, schema_version, delivery_type,
    time_source, time_quality, device_utc_raw, device_utc, device_uptime_ms,
    time_uncertainty_ms, server_received_at, persisted_at, observation_sha256, data)
OVERRIDING SYSTEM VALUE
SELECT id, %(node)s, boot, seq, id, 'generic-env', 1, '1.0',
       CASE WHEN cls = 'OUT_OF_ORDER' THEN 'BACKLOG' ELSE 'LIVE' END,
       src,
       CASE src WHEN 'NTP' THEN 'SYNCED' WHEN 'ESTIMATED' THEN 'UNSYNCED'
                ELSE 'NO_DEVICE_TIME' END,
       CASE WHEN src = 'NONE' THEN NULL
            ELSE to_char(dev AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') END,
       CASE WHEN src = 'NONE' THEN NULL ELSE dev END,
       seq * 1000, CASE WHEN src = 'NTP' THEN 5 WHEN src = 'ESTIMATED' THEN 250 END,
       received, received + interval '3 ms',
       sha256(convert_to(%(node)s || ':' || boot || ':' || seq || ':' || data::text, 'UTF8')),
       data
FROM p;

-- Recepciones no canónicas: ~1 %% DUPLICATED (mismos bytes), ~0,01 %% IDENTITY_CONFLICT.
INSERT INTO raw_messages (raw_message_id, server_received_at, persisted_at, receiver_id,
    broker_id, topic, mqtt_qos, mqtt_retain, mqtt_dup, payload, payload_sha256, payload_size,
    validation_status, node_id, boot_counter, sample_sequence, classification, observation_id)
OVERRIDING SYSTEM VALUE
SELECT {extra_base} + id, received + interval '30 s', received + interval '30.003 s',
       'worker-1', 'mosquitto-bench',
       'iot/v1/' || %(tenant)s || '/' || %(node)s || '/telemetry', 1, false, true,
       CASE WHEN abs(h) %% 10000 = 55 THEN payload || convert_to(' ', 'UTF8') ELSE payload END,
       sha256(CASE WHEN abs(h) %% 10000 = 55 THEN payload || convert_to(' ', 'UTF8')
                   ELSE payload END),
       octet_length(payload) + CASE WHEN abs(h) %% 10000 = 55 THEN 1 ELSE 0 END,
       'ACCEPTED', %(node)s, boot, seq,
       CASE WHEN abs(h) %% 10000 = 55 THEN 'IDENTITY_CONFLICT' ELSE 'DUPLICATED' END, id
FROM p WHERE abs(h) %% 100 = 55;

-- Rechazos (~0,1 %%): bytes inválidos guardados tal cual.
INSERT INTO raw_messages (raw_message_id, server_received_at, persisted_at, receiver_id,
    broker_id, topic, mqtt_qos, mqtt_retain, mqtt_dup, payload, payload_sha256, payload_size,
    validation_status, rejection_code, rejection_detail, node_id)
OVERRIDING SYSTEM VALUE
SELECT 2 * {extra_base} + id, received + interval '1 ms', received + interval '4 ms',
       'worker-0', 'mosquitto-bench',
       'iot/v1/' || %(tenant)s || '/' || %(node)s || '/telemetry', 1, false, false,
       substring(payload from 1 for 40), sha256(substring(payload from 1 for 40)),
       least(40, octet_length(payload)), 'REJECTED', 'INVALID_JSON',
       jsonb_build_object('detail', 'bench'), %(node)s
FROM p WHERE abs(h) %% 1000 = 9;

-- Auditoría: huecos detectados y conflictos.
INSERT INTO audit_events (occurred_at, actor_type, actor_id, event_type, severity, tenant_id,
    node_id, observation_id, details)
SELECT received + interval '5 ms', 'worker', 'worker-0', 'SEQUENCE_GAP_DETECTED', 'WARNING',
       %(tenant)s, %(node)s, id,
       jsonb_build_object('boot_counter', boot, 'from', seq - 1, 'to', seq - 1)
FROM p WHERE seq > 0 AND NOT EXISTS (
    SELECT 1 FROM g g2 WHERE g2.boot = p.boot AND g2.seq = p.seq - 1);
INSERT INTO audit_events (occurred_at, actor_type, actor_id, event_type, severity, tenant_id,
    node_id, observation_id, details)
SELECT received + interval '30 s', 'worker', 'worker-1', 'IDENTITY_CONFLICT', 'CRITICAL',
       %(tenant)s, %(node)s, id, jsonb_build_object('boot_counter', boot)
FROM p WHERE abs(h) %% 10000 = 55;

INSERT INTO node_state (node_id, last_seen_at, last_boot_counter, last_sample_sequence,
    last_observation_id)
SELECT %(node)s, received, boot, seq, id FROM p ORDER BY boot DESC, seq DESC LIMIT 1
ON CONFLICT (node_id) DO NOTHING;
"""

FINAL_SQL = """
SET session_replication_role = replica;
INSERT INTO audit_events (occurred_at, actor_type, actor_id, event_type, severity, details)
SELECT timestamptz '2026-01-01 00:00:00+00' + make_interval(days => d, hours => 3),
       'worker', 'worker-' || (d % 2), 'WORKER_DISCONNECTED', 'WARNING',
       '{"reason": "bench"}'
FROM generate_series(0, 60) d;
INSERT INTO audit_events (occurred_at, actor_type, actor_id, event_type, severity, details)
SELECT timestamptz '2026-01-01 00:00:00+00' + make_interval(days => d, hours => 3, mins => 5),
       'worker', 'worker-' || (d % 2), 'WORKER_CONNECTED', 'INFO', '{}'
FROM generate_series(0, 60) d;
SELECT setval(pg_get_serial_sequence('raw_messages', 'raw_message_id'),
              (SELECT max(raw_message_id) FROM raw_messages));
SELECT setval(pg_get_serial_sequence('observations', 'observation_id'),
              (SELECT max(observation_id) FROM observations));
"""


def seed_node(dsn: str, nidx: int, n_obs: int) -> tuple[str, float]:
    node = f"bench-node-{nidx:03d}"
    tenant = f"bench-t{nidx % 3 + 1}"
    t0 = time.monotonic()
    sql = NODE_SQL.format(
        node_stride=NODE_STRIDE, boot_stride=BOOT_STRIDE, boots=BOOTS, extra_base=EXTRA_BASE
    )
    # ClientCursor: varias sentencias con parámetros en una sola llamada.
    with psycopg.connect(dsn, cursor_factory=psycopg.ClientCursor) as conn:
        conn.execute("SET work_mem = '512MB'")
        conn.execute(
            sql,  # type: ignore[arg-type]
            {"node": node, "tenant": tenant, "nidx": nidx, "per_boot": n_obs // BOOTS},
            prepare=False,
        )
        conn.commit()
    return node, time.monotonic() - t0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", required=True)
    ap.add_argument("--nodes", type=int, default=24)
    ap.add_argument("--obs-per-node", type=int, default=500_000)
    ap.add_argument("--hot-node-obs", type=int, default=3_000_000)
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()
    assert args.hot_node_obs // BOOTS < BOOT_STRIDE

    with psycopg.connect(args.dsn, autocommit=True) as conn:
        conn.execute(CATALOG)  # type: ignore[arg-type]
    jobs = [(0, args.hot_node_obs)] + [(i, args.obs_per_node) for i in range(1, args.nodes)]
    t0 = time.monotonic()
    with ThreadPoolExecutor(args.jobs) as pool:
        for node, secs in pool.map(lambda j: seed_node(args.dsn, *j), jobs):
            print(f"{node}: {secs:.1f} s", flush=True)
    with psycopg.connect(args.dsn, autocommit=True) as conn:
        conn.execute(FINAL_SQL)  # type: ignore[arg-type]
        conn.execute("VACUUM (ANALYZE)")
    print(f"total {time.monotonic() - t0:.1f} s")


if __name__ == "__main__":
    main()
