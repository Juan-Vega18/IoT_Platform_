"""Escenarios cortos del banco contra Mosquitto y PostgreSQL reales (Docker).

Cada escenario levanta su propio proyecto de Compose (bench/docker-compose.bench.yml),
así que no depende de infra/docker-compose.test.yml.
"""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from bench.scenarios import Params, run


def _docker_ok() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _docker_ok() and os.getenv("IOT_TEST_REQUIRE_INFRA") != "1",
                       reason="Docker no disponible"),
]

SHORT = Params(nodes=3, rate_hz=2.0, outage_seconds=12, warmup_seconds=5, tail_seconds=5,
               duration_seconds=15, duplicate_rate=0.05, drain_timeout=180)


@pytest.mark.parametrize("scenario", [
    "worker-down", "db-down", "two-replicas", "node-reboot-offline", "all-nodes-offline",
    "classification",
])
def test_escenario_sin_perdidas(scenario, tmp_path):
    params = Params(**{**SHORT.__dict__, "replicas": 2 if scenario == "two-replicas" else 1})
    report = run(scenario, params, tmp_path / "report.json", tmp_path)
    failed = [name for name, ok in report["checks"].items() if not ok]
    assert report["verdict"] == "PASS", failed
    assert report["missing_count"] == 0
    assert report["classification_mismatch_count"] == 0
    if scenario == "db-down":
        assert report["persisted_during_db_outage"] == 0


@pytest.mark.parametrize("scenario", ["broker-down", "broker-crash"])
def test_broker_reiniciado_sin_perdidas(scenario, tmp_path):
    """R9 de ADR-007, cerrado por ADR-008: la suscripción exclusiva sobrevive al reinicio."""
    report = run(scenario, SHORT, tmp_path / "report.json", tmp_path)
    failed = [name for name, ok in report["checks"].items() if not ok]
    assert report["verdict"] == "PASS", failed
    assert report["missing_count"] == 0
    assert report["classification_mismatch_count"] == 0


@pytest.mark.xfail(strict=True, reason=(
    "Hallazgo T2.8 (ADR-008): Mosquitto 2 no restaura las suscripciones $share tras "
    "reiniciar; en modo shared lo publicado antes de la resuscripción se pierde."
))
def test_broker_reiniciado_modo_shared_pierde(tmp_path):
    params = Params(**{**SHORT.__dict__, "subscription_mode": "shared"})
    report = run("broker-down", params, tmp_path / "report.json", tmp_path)
    assert report["missing_count"] == 0
