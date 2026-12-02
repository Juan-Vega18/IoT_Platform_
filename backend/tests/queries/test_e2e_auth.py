"""Extremo a extremo con la autenticación real del módulo de login (``app.core``).

Usa las fixtures de ``backend/tests/conftest.py`` (JWT real, ``create_app`` con el
router de consultas incluido, login de BD miembro de ``iot_api``). Si el módulo de
login no está en la rama, se omite.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest

pytest.importorskip("app.core.deps", reason="módulo de login (app.core) no presente")

from . import seed  # noqa: E402

pytestmark = pytest.mark.integration


async def test_real_auth_and_tenant_filter(client: Any, world: dict, sql_admin: Any) -> None:
    node_id = f"q-{uuid.uuid4().hex[:10]}"
    r = await client.post(
        f"/tenants/{world['tenant_id']}/nodes",
        headers=world["owner"].h,
        json={
            "node_id": node_id,
            "device_type_id": world["device_type_id"],
            "device_type_version": 1,
        },
    )
    assert r.status_code == 201, r.text
    # Evidencia como la escribe el worker (fila cruda + observación canónica).
    for seq in range(3):
        seed.observation(
            sql_admin,
            world["tenant_id"],
            node_id,
            1,
            seq,
            {"temperature_c": 20.0 + seq},
            received=seed.T0 + timedelta(seconds=seq),
            device_type=world["device_type_id"],
        )

    ok = await client.get(f"/nodes/{node_id}/observations", headers=world["viewer"].h)
    assert ok.status_code == 200, ok.text
    assert [o["sample_sequence"] for o in ok.json()["items"]] == [2, 1, 0]
    rep = await client.get(f"/nodes/{node_id}/integrity", headers=world["viewer"].h)
    assert rep.json()["status"] == "OK"

    assert (
        await client.get(f"/nodes/{node_id}/observations", headers=world["outsider"].h)
    ).status_code == 404
    assert (await client.get(f"/nodes/{node_id}/observations")).status_code == 401
    assert (
        await client.get(f"/nodes/{node_id}/observations", headers=world["admin"].h)
    ).status_code == 200
