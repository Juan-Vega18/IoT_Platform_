# API (`backend/`)

FastAPI + SQLAlchemy 2 async (psycopg 3) sobre el esquema de ADR-004/006. Diseño de autenticación, catálogo y credenciales MQTT: [`docs/AUTENTICACION-Y-CATALOGO.md`](docs/AUTENTICACION-Y-CATALOGO.md). Contrato: [`openapi.json`](openapi.json) (también en `/api/v1/openapi.json` y `/api/v1/docs`).

## Rutas (`/api/v1`)

| Área | Rutas |
|---|---|
| Sesión | `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout`, `GET /auth/me`, `POST /auth/change-password` |
| Usuarios (admin) | `GET/POST /users`, `GET/PATCH /users/{user_id}` |
| Tenants | `GET/POST /tenants`, `GET/PATCH /tenants/{tenant_id}`, `GET /tenants/{tenant_id}/members`, `PUT/DELETE /tenants/{tenant_id}/members/{user_id}`, `GET /tenants/{tenant_id}/admin-events` |
| Tipos de dispositivo | `GET/POST /device-types`, `GET /device-types/{id}/versions/{version}` |
| Nodos | `GET/POST /tenants/{tenant_id}/nodes`, `GET/PATCH /nodes/{node_id}`, `POST /nodes/{node_id}/retire` |
| Credenciales MQTT | `GET/POST /nodes/{node_id}/mqtt-credentials`, `POST /nodes/{node_id}/mqtt-credentials/{id}/revoke` |
| Consultas (solo lectura) | `app/queries/` (hilo aparte), incluidas automáticamente si existen |

Errores: `application/problem+json` (RFC 9457).

## Puesta en marcha

```bash
cd backend
pip install -e '.[dev]'

# 1. Esquema: primero el worker, después la API (superusuario la primera vez, ADR-006)
DATABASE_URL=postgresql://... alembic -c ../worker/alembic.ini upgrade head
IOT_API_MIGRATION_DATABASE_URL=postgresql://... alembic -c alembic.ini upgrade head

# 2. Login de la API: un rol LOGIN miembro de iot_api (nunca el superusuario)
#    CREATE ROLE iot_api_app LOGIN PASSWORD '...' IN ROLE iot_api;

# 3. Variables (ver .env.example) y arranque
export IOT_API_DATABASE_URL=postgresql://iot_api_app:...@host/db
export IOT_API_JWT_SECRET=...            # ≥ 32 caracteres, aleatorio
python -m app.cli create-admin --email admin@example.org
python -m app.cli seed-device-types --dir ../docs/contracts/v1/device-types
uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000
```

## Tests

```bash
docker compose -f ../infra/docker-compose.test.yml up -d postgres
pytest                         # IOT_TEST_REQUIRE_INFRA=1 para fallar si no hay Postgres
ruff check . && mypy app
python scripts/export_openapi.py   # regenerar openapi.json (un test lo vigila)
```
