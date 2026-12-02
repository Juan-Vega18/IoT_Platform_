# backend/

API FastAPI de la plataforma. **Sin implementar todavía.**

## Responsabilidad

- **Login de usuario** y gestión de sesiones (método por decidir en ADR: sesión o JWT).
- **Usuarios y propiedad de nodos**: cada usuario ve solo sus nodos.
- **Registro de N nodos** y emisión de sus credenciales MQTT.
- **Consulta de datos** guardados por el worker (REST) y, más adelante, tiempo real (WebSocket).

La API **no se suscribe a MQTT**: solo lee y escribe en PostgreSQL. La ingesta es del [`worker/`](../worker/README.md).

## Estructura prevista

```text
backend/
├── pyproject.toml
├── src/backend/
│   ├── main.py          aplicación FastAPI
│   ├── config.py        variables de entorno
│   ├── db.py            conexión y sesiones de base de datos
│   ├── auth/            login, hash de contraseñas, tokens
│   ├── nodes/           registro y credenciales de nodos
│   └── telemetry/       consultas de observaciones
├── migrations/          esquema de base de datos (Alembic)
└── tests/
```

Decisiones abiertas que afectan a este módulo: modelo de usuarios y roles, método de autenticación, contratos REST/WebSocket ([visión y requisitos §4](../docs/plataforma-nueva/VISION_Y_REQUISITOS.md)).
