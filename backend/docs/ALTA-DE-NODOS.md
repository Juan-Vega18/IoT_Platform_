# Alta robusta de nodos

Ver [ADR-008](../../docs/architecture/decisions/ADR-008-alta-robusta-de-nodos.md). Código en `app/onboarding/`.

| Método y ruta | Rol | Qué hace |
|---|---|---|
| `POST /tenants/{t}/nodes/onboard` | operator | Nodo + foto (base64, opcional) + ficha v1 + credencial MQTT, en una transacción |
| `GET /nodes/{id}/profile` | viewer | Ficha vigente (404 si el nodo es anterior al asistente) |
| `GET /nodes/{id}/profile/versions` | viewer | Todas las versiones, de la más reciente a la primera |
| `PUT /nodes/{id}/profile` | operator | Versión nueva (`expected_version`; 409 si cambió) |
| `POST /nodes/{id}/photos` | operator | Foto como cuerpo binario (`image/jpeg`, `image/png`, `image/webp`, ≤ 2 MiB) |
| `GET /nodes/{id}/photos[/{photo_id}]` | viewer | Lista o bytes de la foto |
| `GET /nodes/{id}/onboarding-kit` | viewer | Topic, JSON de ejemplo, reglas y código (sin contraseña) |
| `POST /nodes/{id}/contract-check` | viewer | ¿Lo aceptaría el worker? Motivo, pista y clasificación prevista |
| `GET /device-types/{id}/versions/{v}/fields` | usuario | Campos de `data` con rango y nulabilidad |
| `GET/POST /tenants/{t}/simulations` | viewer / operator | Nodos simulados del tenant / crear uno (máx. 10 en marcha) |
| `GET/PATCH /simulations/{id}` | viewer / operator | Arrancar, detener o cambiar la configuración (`expected_revision`) |

Eventos de auditoría nuevos: `NODE_PHOTO_UPLOADED`, `NODE_PROFILE_VERSIONED`, `SIMULATION_CREATED`, `SIMULATION_UPDATED` (y `NODE_REGISTERED` con `via`).
