"""Payload crudo con SHA-256 y exportación con trazabilidad."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
from typing import Any

import pyarrow.parquet as pq
import pytest

from .conftest import ANA

BASE = "/api/v1/nodes/lab-a-node-001"


def test_raw_detail_returns_exact_bytes_and_verified_hash(q_client: Any, ids: dict) -> None:
    _, raw_id = ids[(1, 0)]
    body = q_client.get(f"/api/v1/raw-messages/{raw_id}", headers=ANA).json()
    payload = base64.b64decode(body["payload_base64"])
    assert hashlib.sha256(payload).hexdigest() == body["payload_sha256"]
    assert body["integrity"]["sha256_matches"] and body["integrity"]["size_matches"]
    assert body["payload_utf8"] == payload.decode()
    assert body["observation_sha256"] and body["canonical_raw_message_id"] is None


def test_raw_detail_of_duplicate_points_to_canonical(q_client: Any, ids: dict) -> None:
    body = q_client.get(f"/api/v1/raw-messages/{ids['dup']}", headers=ANA).json()
    assert body["classification"] == "DUPLICATED"
    assert body["canonical_raw_message_id"] == ids[(1, 1)][1]


def test_rejected_non_utf8_bytes_are_returned_untouched(q_client: Any, ids: dict) -> None:
    raw = ids["rej_unknown"]
    body = q_client.get(f"/api/v1/raw-messages/{raw}", headers=ANA).json()
    assert base64.b64decode(body["payload_base64"]) == b"\xff\xfe no utf8"
    assert body["payload_utf8"] is None and body["rejection_code"] == "UNKNOWN_NODE"
    r = q_client.get(f"/api/v1/raw-messages/{raw}/payload", headers=ANA)
    assert r.content == b"\xff\xfe no utf8"
    digest = hashlib.sha256(r.content).digest()
    assert r.headers["repr-digest"] == f"sha-256=:{base64.b64encode(digest).decode()}:"
    assert r.headers["x-payload-sha256-verified"] == "true"


def test_raw_list_filters(q_client: Any, ids: dict) -> None:
    def ids_of(q: str) -> list[int]:
        return [
            r["raw_message_id"]
            for r in q_client.get(f"/api/v1/raw-messages?{q}", headers=ANA).json()["items"]
        ]

    assert ids_of("node_id=lab-a-node-001&classification=DUPLICATED") == [ids["dup"]]
    assert ids_of("node_id=lab-a-node-001&classification=IDENTITY_CONFLICT") == [ids["conflict"]]
    assert set(ids_of("validation_status=REJECTED")) == {ids["rej_node"], ids["rej_unknown"]}
    assert ids_of("node_id=lab-a-node-001&boot_counter=1&sample_sequence=1") == [
        ids["dup"],
        ids[(1, 1)][1],
    ]
    # Paginación completa sin repetir.
    seen, cursor = [], None
    while True:
        q = "node_id=lab-a-node-001&limit=3" + (f"&cursor={cursor}" if cursor else "")
        body = q_client.get(f"/api/v1/raw-messages?{q}", headers=ANA).json()
        seen += [r["raw_message_id"] for r in body["items"]]
        cursor = body["next_cursor"]
        if not cursor:
            break
    assert len(seen) == len(set(seen)) == 12  # 9 canónicas + dup + conflicto + 1 rechazo


def _csv(body: str) -> tuple[dict[str, Any], list[dict[str, str]], str]:
    meta: dict[str, Any] = {}
    lines = body.splitlines()
    data_lines = []
    end = ""
    for line in lines:
        if line.startswith("# fin:"):
            end = line
        elif line.startswith("# "):
            k, v = line[2:].split(": ", 1)
            meta[k] = json.loads(v)
        else:
            data_lines.append(line)
    return meta, list(csv.DictReader(io.StringIO("\n".join(data_lines)))), end


def test_export_csv_with_traceability(q_client: Any) -> None:
    r = q_client.get(f"{BASE}/export?format=csv&fields=temperature_c", headers=ANA)
    assert r.status_code == 200
    assert r.headers["x-export-sha256"] == hashlib.sha256(r.content).hexdigest()
    assert r.headers["x-export-rows"] == "9"
    assert json.loads(r.headers["x-export-query"])["node_id"] == "lab-a-node-001"
    meta, rows, end = _csv(r.text)
    assert meta["node_id"] == "lab-a-node-001" and meta["tenant_id"] == "lab-a"
    assert meta["export_id"] == r.headers["x-export-id"]
    assert end == "# fin: filas=9"
    assert len(rows) == 9
    first = rows[0]
    assert first["record_type"] == "observation"
    assert first["device_utc_raw"] == "2026-12-01T11:59:59.750000Z"
    assert float(first["data.temperature_c"]) == 20.0
    assert len(first["observation_sha256"]) == 64 and len(first["payload_sha256"]) == 64
    assert json.loads(first["data_json"]) == {"temperature_c": 20.0, "relative_humidity_pct": 40}


def test_export_payload_hash_matches_raw_bytes(q_client: Any) -> None:
    r = q_client.get(f"{BASE}/export?format=ndjson&include_raw=true", headers=ANA)
    for line in r.text.splitlines():
        rec = json.loads(line)
        raw = base64.b64decode(rec["payload_base64"])
        assert hashlib.sha256(raw).hexdigest() == rec["payload_sha256"]


def test_export_with_duplicates(q_client: Any, ids: dict) -> None:
    r = q_client.get(
        f"{BASE}/export?format=csv&include_duplicates=true&embed_metadata=false", headers=ANA
    )
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) == 11
    rec = [x for x in rows if x["record_type"] == "reception"]
    assert {x["classification"] for x in rec} == {"DUPLICATED", "IDENTITY_CONFLICT"}
    assert all(x["data_json"] == "" and x["device_utc"] == "" for x in rec)


def test_export_parquet_metadata(q_client: Any) -> None:
    r = q_client.get(f"{BASE}/export?format=parquet&fields=temperature_c", headers=ANA)
    assert r.status_code == 200
    assert r.headers["x-export-sha256"] == hashlib.sha256(r.content).hexdigest()
    table = pq.read_table(io.BytesIO(r.content))
    assert table.num_rows == 9
    meta = json.loads(table.schema.metadata[b"iot.export"])
    assert meta["row_count"] == 9 and meta["node_id"] == "lab-a-node-001"
    assert str(table.schema.field("server_received_at").type) == "timestamp[us, tz=UTC]"
    assert table.column("data.temperature_c").to_pylist()[0] == 20.0


def test_export_never_truncates_silently(q_client: Any) -> None:
    r = q_client.get(f"{BASE}/export?format=csv&max_rows=5", headers=ANA)
    assert r.status_code == 413


@pytest.mark.parametrize("fmt", ["csv", "ndjson", "parquet"])
def test_export_is_reproducible(q_client: Any, fmt: str) -> None:
    """Mismos parámetros → mismas filas (solo cambian id, fecha y snapshot)."""
    a = q_client.get(f"{BASE}/export?format={fmt}&embed_metadata=false", headers=ANA)
    b = q_client.get(f"{BASE}/export?format={fmt}&embed_metadata=false", headers=ANA)
    if fmt == "parquet":
        assert pq.read_table(io.BytesIO(a.content)).equals(pq.read_table(io.BytesIO(b.content)))
    else:
        assert a.content == b.content
