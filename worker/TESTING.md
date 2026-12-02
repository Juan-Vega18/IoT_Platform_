# Pruebas del worker

## Requisitos

- Python 3.12 y [uv](https://docs.astral.sh/uv/).
- Docker (solo para los tests de integración marcados con `integration`).

## Entorno

Desde `worker/`:

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev]'
```

Las pruebas unitarias no leen ningún `.env` real. Para probar a mano con un
broker local, copia `.env.v1.example` a `.env` y ajusta los valores; `.env`
está ignorado por Git.

## Servicios de integración

```bash
docker compose -f ../infra/docker-compose.test.yml up -d
```

Publica PostgreSQL 16 en `127.0.0.1:55432` y Mosquitto en `127.0.0.1:18831`.
Mosquitto usa `infra/mosquitto/mosquitto.test.conf`, con persistencia en un
volumen nombrado para que los tests de reinicio conserven sesiones y colas.

Para apagar y limpiar:

```bash
docker compose -f ../infra/docker-compose.test.yml down -v
```

## Comandos

```bash
.venv/bin/pytest -q          # pruebas unitarias
.venv/bin/pytest -q -m integration   # requiere los servicios de arriba
.venv/bin/ruff check .
.venv/bin/mypy src
```

CI ejecuta toda la suite con `IOT_TEST_REQUIRE_INFRA=1`, por lo que las pruebas
de integración fallan si PostgreSQL o Mosquitto no están disponibles; no se
omiten silenciosamente.
