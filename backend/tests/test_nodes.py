"""Registro de nodos, identidad inmutable, credenciales MQTT y salud calculada."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import psycopg
import pytest
from argon2 import PasswordHasher

from tests.conftest import unique


async def _create(client: httpx.AsyncClient, w: dict[str, Any], **extra: Any) -> dict[str, Any]:
    node_id = extra.pop("node_id", None) or unique("node")
    r = await client.post(
        f"/tenants/{w['tenant_id']}/nodes",
        headers=w["operator"].h,
        json={
            "node_id": node_id,
            "device_type_id": w["device_type_id"],
            "device_type_version": 1,
            **extra,
        },
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


async def test_alta_de_nodo_con_credencial_mqtt_unica(
    world: dict[str, Any], client: httpx.AsyncClient, sql_admin: psycopg.Connection[Any]
) -> None:
    created = await _create(client, world, alias="Sala 1", initial_boot_counter=7)
    node, mqtt = created["node"], created["mqtt"]
    t, n = world["tenant_id"], node["node_id"]
    assert node["status"] == "active" and node["initial_boot_counter"] == 7
    assert node["topic"] == f"iot/v1/{t}/{n}/telemetry"
    assert node["health"]["status"] == "never" and node["state"] is None
    assert mqtt["client_id"] == mqtt["username"] == n
    assert mqtt["publish_topics"] == [f"iot/v1/{t}/{n}/telemetry", f"iot/v1/{t}/{n}/status"]
    assert mqtt["host"] == "broker.test" and len(mqtt["password"]) >= 40
    # La contraseña no se guarda: solo su hash argon2id, que sí la verifica.
    stored = sql_admin.execute(
        "SELECT password_hash FROM node_mqtt_credentials WHERE node_id = %s", (n,)
    ).fetchone()[0]
    assert mqtt["password"] not in stored and PasswordHasher().verify(stored, mqtt["password"])
    # Ni la ficha ni el historial vuelven a mostrarla.
    ficha = (await client.get(f"/nodes/{n}", headers=world["viewer"].h)).json()
    assert "password" not in json.dumps(ficha)
    assert ficha["mqtt_credential"]["credential_id"] == mqtt["credential_id"]
    hist = (await client.get(f"/nodes/{n}/mqtt-credentials", headers=world["operator"].h)).json()
    assert mqtt["password"] not in json.dumps(hist)
    events = [
        r[0]
        for r in sql_admin.execute(
            "SELECT event_type FROM audit_events WHERE node_id = %s ORDER BY audit_event_id", (n,)
        ).fetchall()
    ]
    assert events == ["NODE_REGISTERED", "MQTT_CREDENTIAL_ISSUED"]


async def test_node_id_global_y_nunca_reutilizado(
    world: dict[str, Any], client: httpx.AsyncClient, make_user: Any
) -> None:
    created = await _create(client, world)
    n = created["node"]["node_id"]
    r = await client.post(
        f"/nodes/{n}/retire", headers=world["owner"].h, json={"reason": "fin de campaña"}
    )
    assert r.status_code == 200
    # Mismo tenant después de la baja.
    r = await client.post(
        f"/tenants/{world['tenant_id']}/nodes",
        headers=world["operator"].h,
        json={"node_id": n, "device_type_id": world["device_type_id"], "device_type_version": 1},
    )
    assert r.status_code == 409
    # Otro tenant.
    admin = world["admin"]
    other = unique("otro")
    await client.post("/tenants", headers=admin.h, json={"tenant_id": other, "name": "Otro"})
    r = await client.post(
        f"/tenants/{other}/nodes",
        headers=admin.h,
        json={"node_id": n, "device_type_id": world["device_type_id"], "device_type_version": 1},
    )
    assert r.status_code == 409


async def test_permisos_por_rol_y_tenant(world: dict[str, Any], client: httpx.AsyncClient) -> None:
    t = world["tenant_id"]
    payload = {
        "node_id": unique("n"),
        "device_type_id": world["device_type_id"],
        "device_type_version": 1,
    }
    assert (
        await client.post(f"/tenants/{t}/nodes", headers=world["viewer"].h, json=payload)
    ).status_code == 403
    assert (
        await client.post(f"/tenants/{t}/nodes", headers=world["outsider"].h, json=payload)
    ).status_code == 404
    created = await _create(client, world)
    n = created["node"]["node_id"]
    assert (await client.get(f"/nodes/{n}", headers=world["outsider"].h)).status_code == 404
    assert (await client.get(f"/nodes/{n}", headers=world["viewer"].h)).status_code == 200
    assert (
        await client.post(
            f"/nodes/{n}/retire", headers=world["operator"].h, json={"reason": "no autorizado"}
        )
    ).status_code == 403
    assert (
        await client.get(f"/nodes/{n}/mqtt-credentials", headers=world["viewer"].h)
    ).status_code == 403
    r = await client.post(
        f"/tenants/{t}/nodes",
        headers=world["operator"].h,
        json={**payload, "node_id": unique("n"), "device_type_version": 9},
    )
    assert r.status_code == 422


async def test_editar_alias_y_version_con_auditoria(
    world: dict[str, Any], client: httpx.AsyncClient, sql_admin: psycopg.Connection[Any]
) -> None:
    created = await _create(client, world)
    n = created["node"]["node_id"]
    r = await client.patch(
        f"/nodes/{n}", headers=world["operator"].h, json={"device_type_version": 2}
    )
    assert r.status_code == 422  # v2 aún no existe
    v2 = {"type": "object", "properties": {"temperature_c": {"type": "number"}}}
    r = await client.post(
        "/device-types",
        headers=world["admin"].h,
        json={"device_type_id": world["device_type_id"], "version": 2, "data_schema": v2},
    )
    assert r.status_code in (201, 409)
    r = await client.patch(
        f"/nodes/{n}",
        headers=world["operator"].h,
        json={"alias": "Nuevo", "device_type_version": 2},
    )
    assert r.status_code == 200
    assert r.json()["alias"] == "Nuevo" and r.json()["device_type_version"] == 2
    changes = sql_admin.execute(
        "SELECT details->'changes' FROM audit_events WHERE node_id = %s "
        "AND event_type = 'NODE_UPDATED'",
        (n,),
    ).fetchone()[0]
    assert changes["device_type_version"] == {"before": 1, "after": 2}
    for forbidden in (
        {"node_id": "x"},
        {"tenant_id": "x"},
        {"initial_boot_counter": 3},
        {"status": "active"},
    ):
        r = await client.patch(f"/nodes/{n}", headers=world["operator"].h, json=forbidden)
        assert r.status_code == 422, forbidden


async def test_baja_definitiva_revoca_credencial(
    world: dict[str, Any], client: httpx.AsyncClient
) -> None:
    created = await _create(client, world)
    n = created["node"]["node_id"]
    r = await client.post(
        f"/nodes/{n}/retire", headers=world["owner"].h, json={"reason": "sensor dañado"}
    )
    body = r.json()
    assert body["status"] == "retired" and body["retired_at"]
    assert body["health"]["status"] == "retired" and body["mqtt_credential"] is None
    hist = (await client.get(f"/nodes/{n}/mqtt-credentials", headers=world["owner"].h)).json()
    assert hist[0]["revoke_reason"] == "NODE_RETIRED"
    assert (
        await client.post(f"/nodes/{n}/retire", headers=world["owner"].h, json={"reason": "otra"})
    ).status_code == 409
    assert (
        await client.patch(f"/nodes/{n}", headers=world["owner"].h, json={"alias": "x"})
    ).status_code == 409
    assert (
        await client.post(f"/nodes/{n}/mqtt-credentials", headers=world["owner"].h)
    ).status_code == 409
    listed = (
        await client.get(f"/tenants/{world['tenant_id']}/nodes", headers=world["viewer"].h)
    ).json()
    assert n not in [x["node_id"] for x in listed]
    retired = (
        await client.get(
            f"/tenants/{world['tenant_id']}/nodes",
            headers=world["viewer"].h,
            params={"status": "retired"},
        )
    ).json()
    assert n in [x["node_id"] for x in retired]


async def test_rotar_y_revocar_credencial(world: dict[str, Any], client: httpx.AsyncClient) -> None:
    created = await _create(client, world)
    n, first = created["node"]["node_id"], created["mqtt"]
    r = await client.post(f"/nodes/{n}/mqtt-credentials", headers=world["operator"].h)
    assert r.status_code == 201
    second = r.json()
    assert second["password"] != first["password"]
    hist = (await client.get(f"/nodes/{n}/mqtt-credentials", headers=world["operator"].h)).json()
    assert [h["revoke_reason"] for h in hist] == [None, "ROTATED"]
    r = await client.post(
        f"/nodes/{n}/mqtt-credentials/{first['credential_id']}/revoke",
        headers=world["operator"].h,
        json={"reason": "ya rotada"},
    )
    assert r.status_code == 409
    r = await client.post(
        f"/nodes/{n}/mqtt-credentials/{second['credential_id']}/revoke",
        headers=world["operator"].h,
        json={"reason": "fuga"},
    )
    assert r.status_code == 200 and r.json()["revoke_reason"] == "REVOKED"
    ficha = (await client.get(f"/nodes/{n}", headers=world["viewer"].h)).json()
    assert ficha["mqtt_credential"] is None


def _insert_obs(
    sql_admin: psycopg.Connection[Any],
    node_id: str,
    dt: str,
    boot: int,
    seq: int,
    received: datetime,
    classification: str = "NEW",
) -> int:
    payload = json.dumps(
        {
            "schema_version": "1.0",
            "message_type": "telemetry",
            "device_type": {"id": dt, "version": 1},
            "node": {"id": node_id, "boot_counter": boot, "firmware": "fw-1.2.3"},
            "sampling": {"sample_sequence": seq, "period_ms": 1000},
            "time": {"source": "NONE", "uptime_ms": 1},
            "delivery": {"type": "LIVE"},
            "data": {"temperature_c": 21.5},
        }
    ).encode()
    raw_id = sql_admin.execute(
        """
        INSERT INTO raw_messages (server_received_at, receiver_id, broker_id, topic, mqtt_qos,
            mqtt_retain, mqtt_dup, payload, payload_sha256, payload_size, validation_status,
            node_id, boot_counter, sample_sequence, classification)
        VALUES (%s, 'w1', 'test', 't', 1, false, false, %s, %s, %s, 'ACCEPTED', %s, %s, %s, %s)
        RETURNING raw_message_id
        """,
        (
            received,
            payload,
            hashlib.sha256(payload).digest(),
            len(payload),
            node_id,
            boot,
            seq,
            classification,
        ),
    ).fetchone()[0]
    if classification == "DUPLICATED":
        return int(raw_id)
    obs_id = sql_admin.execute(
        """
        INSERT INTO observations (node_id, boot_counter, sample_sequence, first_raw_message_id,
            device_type_id, device_type_version, schema_version, delivery_type, time_source,
            time_quality, server_received_at, observation_sha256, data)
        VALUES (%s, %s, %s, %s, %s, 1, '1.0', 'LIVE', 'NONE', 'NO_DEVICE_TIME', %s, %s,
                '{"temperature_c": 21.5}')
        RETURNING observation_id
        """,
        (node_id, boot, seq, raw_id, dt, received, hashlib.sha256(payload).digest()),
    ).fetchone()[0]
    sql_admin.execute(
        "UPDATE raw_messages SET observation_id = %s WHERE raw_message_id = %s", (obs_id, raw_id)
    )
    sql_admin.execute(
        """
        INSERT INTO node_state (node_id, last_seen_at, last_boot_counter, last_sample_sequence,
                                last_observation_id)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (node_id) DO UPDATE SET last_seen_at = EXCLUDED.last_seen_at,
            last_boot_counter = EXCLUDED.last_boot_counter,
            last_sample_sequence = EXCLUDED.last_sample_sequence,
            last_observation_id = EXCLUDED.last_observation_id
        """,
        (node_id, received, boot, seq, obs_id),
    )
    return int(obs_id)


async def test_salud_calculada_desde_la_evidencia(
    world: dict[str, Any], client: httpx.AsyncClient, sql_admin: psycopg.Connection[Any]
) -> None:
    created = await _create(client, world)
    n, dt = created["node"]["node_id"], world["device_type_id"]
    now = datetime.now(UTC)
    for seq in (0, 1, 4):
        _insert_obs(sql_admin, n, dt, 3, seq, now - timedelta(milliseconds=500))
    _insert_obs(sql_admin, n, dt, 3, 4, now, classification="DUPLICATED")
    ficha = (await client.get(f"/nodes/{n}", headers=world["viewer"].h)).json()
    h = ficha["health"]
    assert h["status"] == "receiving" and h["expected_period_ms"] == 1000
    assert h["received_24h"] == 4 and h["duplicates_24h"] == 1
    assert h["missing_now"] == 2  # faltan 2 y 3 (vista missing_sequences)
    assert h["time_quality_last"] == "NO_DEVICE_TIME"
    assert ficha["state"]["last_sample_sequence"] == 4
    assert ficha["state"]["firmware"] == "fw-1.2.3"
    # 10 s sin datos con periodo de 1 s: "late"; 60 s: "silent".
    sql_admin.execute(
        "UPDATE node_state SET last_seen_at = %s WHERE node_id = %s",
        (now - timedelta(seconds=10), n),
    )
    h = (await client.get(f"/nodes/{n}", headers=world["viewer"].h)).json()["health"]
    assert h["status"] == "late"
    sql_admin.execute(
        "UPDATE node_state SET last_seen_at = %s WHERE node_id = %s",
        (now - timedelta(seconds=60), n),
    )
    h = (await client.get(f"/nodes/{n}", headers=world["viewer"].h)).json()["health"]
    assert h["status"] == "silent"


@pytest.mark.parametrize("node_id", ["AB", "con/barra", "ab", "x" * 65, "-empieza"])
async def test_node_id_con_formato_del_contrato(
    world: dict[str, Any], client: httpx.AsyncClient, node_id: str
) -> None:
    r = await client.post(
        f"/tenants/{world['tenant_id']}/nodes",
        headers=world["operator"].h,
        json={
            "node_id": node_id,
            "device_type_id": world["device_type_id"],
            "device_type_version": 1,
        },
    )
    assert r.status_code == 422
