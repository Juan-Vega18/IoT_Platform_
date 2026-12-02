#!/bin/sh
# Prepara la base de datos de la demo. Idempotente: se puede ejecutar en cada arranque.
#   1. Migraciones del worker (ADR-004/006) y después las de la API.
#   2. Logins de servicio: uno miembro de iot_worker y otro de iot_api (ADR-004 §6),
#      nunca el superusuario.
#   3. Tipos de dispositivo de docs/contracts/v1 y el administrador de la plataforma.
set -eu

: "${PG_ADMIN_URL:?}" "${WORKER_DB_PASSWORD:?}" "${API_DB_PASSWORD:?}" "${DEMO_ADMIN_EMAIL:?}"
: "${SIMULATOR_DB_PASSWORD:?}"

python - <<'PY'
import os, time
import psycopg
url = os.environ["PG_ADMIN_URL"]
for _ in range(120):
    try:
        with psycopg.connect(url, connect_timeout=2) as c:
            c.execute("SELECT 1")
        break
    except psycopg.OperationalError:
        time.sleep(1)
else:
    raise SystemExit("PostgreSQL no respondió en 120 s")
PY

echo "== Migraciones del worker"
cd /app/worker && DATABASE_URL="$PG_ADMIN_URL" alembic -c alembic.ini upgrade head
echo "== Migraciones de la API"
cd /app/backend && IOT_API_MIGRATION_DATABASE_URL="$PG_ADMIN_URL" alembic -c alembic.ini upgrade head

echo "== Logins de servicio"
python - <<'PY'
import os
import psycopg
from psycopg import sql
with psycopg.connect(os.environ["PG_ADMIN_URL"], autocommit=True) as c:
    for login, role, password in (
        ("iot_worker_demo", "iot_worker", os.environ["WORKER_DB_PASSWORD"]),
        ("iot_api_demo", "iot_api", os.environ["API_DB_PASSWORD"]),
        ("iot_simulator_demo", "iot_simulator", os.environ["SIMULATOR_DB_PASSWORD"]),
    ):
        exists = c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (login,)).fetchone()
        verb = "ALTER ROLE {} LOGIN PASSWORD {}" if exists else "CREATE ROLE {} LOGIN PASSWORD {}"
        c.execute(sql.SQL(verb).format(sql.Identifier(login), sql.Literal(password)))
        c.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(role), sql.Identifier(login)))
        print(f"{login} ∈ {role}")
PY

echo "== Tipos de dispositivo y administrador"
cd /app/backend
python -m app.cli seed-device-types --dir /app/docs/contracts/v1/device-types
python -m app.cli create-admin --email "$DEMO_ADMIN_EMAIL"
echo "== Base de datos lista"
