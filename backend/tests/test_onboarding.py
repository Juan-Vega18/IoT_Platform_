"""Alta robusta de nodos (api_0003): asistente, ficha versionada, fotos, kit y validador."""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import psycopg
import pytest

from tests.conftest import unique

pytestmark = pytest.mark.integration

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def profile(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "hardware": {
            "platform": "esp32",
            "board": "ESP32-DevKitC V4",
            "mcu_model": "ESP32-WROOM-32E",
            "mcu_revision": "v3.0",
            "firmware_version": "ref-node-0.1.0",
        },
        "sensors": [{"model": "SHT31", "field": "temperature_c", "unit": "°C"}],
        "location": {"site": "Laboratorio A", "room": "Sala limpia"},
        "connectivity": {"kind": "wifi", "network_quality": "intermittent", "network_name": "lab"},
        "power": {"source": "usb"},
        "sampling": {"period_ms": 5000, "clock_source": "NTP"},
    }
    base.update(over)
    return base


async def onboard(client: httpx.AsyncClient, world: dict[str, Any], **extra: Any) -> dict[str, Any]:
    node_id = unique("nodo")
    body = {
        "node": {
            "node_id": node_id,
            "alias": "Sala limpia",
            "device_type_id": world["device_type_id"],
            "device_type_version": 1,
            "initial_boot_counter": 3,
        },
        "profile": profile(),
        **extra,
    }
    r = await client.post(
        f"/tenants/{world['tenant_id']}/nodes/onboard", headers=world["operator"].h, json=body
    )
    assert r.status_code == 201, r.text
    return r.json()


def telemetry(node_id: str, boot: int, seq: int, **data: Any) -> str:
    return json.dumps(
        {
            "schema_version": "1.0",
            "message_type": "telemetry",
            "device_type": {"id": data.pop("_dt"), "version": 1},
            "node": {"id": node_id, "boot_counter": boot, "firmware": "ref-node-0.1.0"},
            "sampling": {"sample_sequence": seq, "period_ms": 5000},
            "time": {"source": "NTP", "device_utc": "2026-12-02T18:00:00.000Z", "uptime_ms": 10},
            "delivery": {"type": "LIVE", "attempt": 1},
            "data": data or {"temperature_c": 21.5},
        }
    )


async def test_alta_completa_en_una_transaccion(
    client: httpx.AsyncClient, world: dict[str, Any], sql_admin: psycopg.Connection[Any]
) -> None:
    photo = {"content_type": "image/png", "data_base64": base64.b64encode(PNG).decode()}
    out = await onboard(client, world, photo=photo)
    node_id = out["node"]["node_id"]
    assert out["mqtt"]["password"] and out["mqtt"]["client_id"] == node_id
    assert out["mqtt"]["topic"] == f"iot/v1/{world['tenant_id']}/{node_id}/telemetry"
    assert out["profile"]["version"] == 1
    assert out["profile"]["photo_id"] is not None
    assert out["profile"]["profile"]["connectivity"]["network_quality"] == "intermittent"
    assert len(out["profile"]["profile_sha256"]) == 64
    events = [
        r[0]
        for r in sql_admin.execute(
            "SELECT event_type FROM audit_events WHERE node_id = %s ORDER BY audit_event_id",
            (node_id,),
        ).fetchall()
    ]
    assert events == [
        "NODE_REGISTERED",
        "NODE_PHOTO_UPLOADED",
        "NODE_PROFILE_VERSIONED",
        "MQTT_CREDENTIAL_ISSUED",
    ]
    # La contraseña no queda guardada en claro en ninguna parte.
    stored = sql_admin.execute(
        "SELECT count(*) FROM audit_events WHERE details::text LIKE %s",
        (f"%{out['mqtt']['password']}%",),
    ).fetchone()
    assert stored is not None and stored[0] == 0
    r = await client.get(
        f"/nodes/{node_id}/photos/{out['profile']['photo_id']}", headers=world["viewer"].h
    )
    assert r.status_code == 200 and r.content == PNG
    assert r.headers["content-type"] == "image/png"


async def test_alta_falla_entera_si_el_node_id_existe(
    client: httpx.AsyncClient, world: dict[str, Any], sql_admin: psycopg.Connection[Any]
) -> None:
    out = await onboard(client, world)
    node_id = out["node"]["node_id"]
    r = await client.post(
        f"/tenants/{world['tenant_id']}/nodes/onboard",
        headers=world["operator"].h,
        json={
            "node": {
                "node_id": node_id,
                "device_type_id": world["device_type_id"],
                "device_type_version": 1,
            },
            "profile": profile(),
        },
    )
    assert r.status_code == 409
    versions = sql_admin.execute(
        "SELECT count(*) FROM node_profiles WHERE node_id = %s", (node_id,)
    ).fetchone()
    assert versions is not None and versions[0] == 1


async def test_alta_valida_permisos_foto_y_ficha(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    url = f"/tenants/{world['tenant_id']}/nodes/onboard"
    node = {
        "node_id": unique("n"),
        "device_type_id": world["device_type_id"],
        "device_type_version": 1,
    }
    r = await client.post(url, headers=world["viewer"].h, json={"node": node, "profile": profile()})
    assert r.status_code == 403
    bad_photo = {
        "content_type": "image/png",
        "data_base64": base64.b64encode(b"no soy png").decode(),
    }
    r = await client.post(
        url,
        headers=world["operator"].h,
        json={"node": node, "profile": profile(), "photo": bad_photo},
    )
    assert r.status_code == 422
    # La ficha no guarda secretos ni campos desconocidos.
    p = profile()
    p["connectivity"]["wifi_password"] = "secreto"
    r = await client.post(url, headers=world["operator"].h, json={"node": node, "profile": p})
    assert r.status_code == 422
    p = profile(hardware={"platform": "simulated"})
    r = await client.post(url, headers=world["operator"].h, json={"node": node, "profile": p})
    assert r.status_code == 422
    r = await client.get(f"/nodes/{node['node_id']}", headers=world["operator"].h)
    assert r.status_code == 404  # nada quedó a medias


async def test_ficha_versionada_con_concurrencia_optimista(
    client: httpx.AsyncClient, world: dict[str, Any], sql_admin: psycopg.Connection[Any]
) -> None:
    node_id = (await onboard(client, world))["node"]["node_id"]
    url = f"/nodes/{node_id}/profile"
    p2 = profile(connectivity={"kind": "ethernet", "network_quality": "stable"})
    r = await client.put(
        url,
        headers=world["operator"].h,
        json={"profile": p2, "expected_version": 1, "change_note": "Pasa a cable"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2
    # Otro usuario con la versión 1 en pantalla: 409, no pisa el cambio.
    r = await client.put(
        url, headers=world["owner"].h, json={"profile": profile(), "expected_version": 1}
    )
    assert r.status_code == 409
    # Sin cambios: no crea versión.
    r = await client.put(
        url, headers=world["operator"].h, json={"profile": p2, "expected_version": 2}
    )
    assert r.status_code == 200 and r.json()["version"] == 2
    r = await client.get(f"{url}/versions", headers=world["viewer"].h)
    assert [v["version"] for v in r.json()] == [2, 1]
    assert r.json()[0]["change_note"] == "Pasa a cable"
    ev = sql_admin.execute(
        "SELECT details FROM audit_events WHERE node_id = %s AND event_type = "
        "'NODE_PROFILE_VERSIONED' ORDER BY audit_event_id DESC LIMIT 1",
        (node_id,),
    ).fetchone()
    assert ev is not None
    assert ev[0]["changes"]["connectivity.kind"] == {"before": "wifi", "after": "ethernet"}
    r = await client.put(
        url, headers=world["viewer"].h, json={"profile": p2, "expected_version": 2}
    )
    assert r.status_code == 403


async def test_versiones_y_fotos_son_inmutables(
    client: httpx.AsyncClient, world: dict[str, Any], sql_admin: psycopg.Connection[Any]
) -> None:
    node_id = (await onboard(client, world))["node"]["node_id"]
    for stmt in (
        "UPDATE node_profiles SET change_note = 'x' WHERE node_id = %s",
        "DELETE FROM node_profiles WHERE node_id = %s",
    ):
        with pytest.raises(psycopg.errors.RaiseException):
            sql_admin.execute(stmt, (node_id,))
    # Una versión que no es la siguiente se rechaza en la base de datos.
    with pytest.raises(psycopg.errors.RaiseException):
        sql_admin.execute(
            "INSERT INTO node_profiles (node_id, version, profile, profile_sha256, created_by) "
            "SELECT %s, 5, '{}'::jsonb, decode(repeat('00', 32), 'hex'), user_id FROM users "
            "LIMIT 1",
            (node_id,),
        )


async def test_subir_foto_y_usarla_en_la_ficha(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    node_id = (await onboard(client, world))["node"]["node_id"]
    h = {**world["operator"].h, "Content-Type": "image/png"}
    r = await client.post(f"/nodes/{node_id}/photos", headers=h, content=PNG)
    assert r.status_code == 201, r.text
    photo_id = r.json()["photo_id"]
    r = await client.post(f"/nodes/{node_id}/photos", headers=h, content=b"\x00" * 10)
    assert r.status_code == 422
    r = await client.post(
        f"/nodes/{node_id}/photos", headers={**h, "Content-Type": "image/gif"}, content=b"GIF89a"
    )
    assert r.status_code == 415
    r = await client.post(f"/nodes/{node_id}/photos", headers=h, content=PNG + b"\x00" * (2 << 20))
    assert r.status_code == 413
    r = await client.put(
        f"/nodes/{node_id}/profile",
        headers=world["operator"].h,
        json={"profile": profile(), "expected_version": 1, "photo_id": photo_id},
    )
    assert r.status_code == 200 and r.json()["photo_id"] == photo_id
    # Una foto de otro nodo no se puede enlazar.
    other = (await onboard(client, world))["node"]["node_id"]
    r = await client.put(
        f"/nodes/{other}/profile",
        headers=world["operator"].h,
        json={"profile": profile(), "expected_version": 1, "photo_id": photo_id},
    )
    assert r.status_code == 422


async def test_kit_de_conexion_sin_secretos(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    out = await onboard(client, world)
    node_id = out["node"]["node_id"]
    r = await client.get(f"/nodes/{node_id}/onboarding-kit", headers=world["viewer"].h)
    assert r.status_code == 200, r.text
    kit = r.json()
    assert kit["topic"] == out["mqtt"]["topic"]
    assert kit["example_payload"]["node"] == {
        "id": node_id,
        "boot_counter": 3,
        "firmware": "ref-node-0.1.0",
    }
    assert kit["example_payload"]["sampling"] == {"sample_sequence": 0, "period_ms": 5000}
    ids = {s["id"] for s in kit["snippets"]}
    assert ids == {"esp-reference", "micropython", "python-linux"}
    text = json.dumps(kit)
    assert out["mqtt"]["password"] not in text
    assert kit["password_placeholder"] in text
    for s in kit["snippets"]:
        if s["language"] == "python":
            compile(s["code"], s["filename"], "exec")
    # El JSON de ejemplo lo acepta el validador del worker.
    r = await client.post(
        f"/nodes/{node_id}/contract-check",
        headers=world["viewer"].h,
        json={"payload": json.dumps(kit["example_payload"])},
    )
    assert r.json()["accepted"] is True, r.text


async def test_validador_explica_por_que_no(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    node_id = (await onboard(client, world))["node"]["node_id"]
    dt = world["device_type_id"]
    url = f"/nodes/{node_id}/contract-check"
    h = world["viewer"].h

    r = await client.post(url, headers=h, json={"payload": telemetry(node_id, 3, 0, _dt=dt)})
    body = r.json()
    assert body["accepted"] is True and body["predicted_classification"] == "NEW"
    assert body["identity"] == {"node_id": node_id, "boot_counter": 3, "sample_sequence": 0}

    r = await client.post(url, headers=h, json={"payload": telemetry(node_id, 3, 7, _dt=dt)})
    assert r.json()["predicted_classification"] == "GAP"

    r = await client.post(
        url, headers=h, json={"payload": telemetry(node_id, 3, 0, _dt=dt, temperature_c="21")}
    )
    body = r.json()
    assert body["accepted"] is False and body["rejection_code"] == "DATA_SCHEMA_INVALID"
    assert body["findings"][0]["path"] == "$.data.temperature_c"
    assert body["findings"][0]["hint"]

    dup = '{"schema_version":"1.0","schema_version":"1.0"}'
    r = await client.post(url, headers=h, json={"payload": dup})
    assert r.json()["rejection_code"] == "DUPLICATE_KEYS"

    r = await client.post(url, headers=h, json={"payload": telemetry("otro-nodo", 3, 0, _dt=dt)})
    assert r.json()["rejection_code"] == "TOPIC_NODE_MISMATCH"

    r = await client.post(url, headers=h, json={"payload": telemetry(node_id, 1, 0, _dt=dt)})
    codes = {f["code"] for f in r.json()["findings"]}
    assert "BOOT_BELOW_INITIAL" in codes

    p = json.loads(telemetry(node_id, 3, 0, _dt=dt))
    p["sampling"]["period_ms"] = 1000
    p["time"] = {"source": "NONE", "uptime_ms": 5}
    r = await client.post(url, headers=h, json={"payload": json.dumps(p)})
    codes = {f["code"] for f in r.json()["findings"]}
    assert {"PERIOD_DIFFERS_FROM_PROFILE", "CLOCK_DIFFERS_FROM_PROFILE"} <= codes

    r = await client.post(url, headers=world["outsider"].h, json={"payload": "{}"})
    assert r.status_code == 404
