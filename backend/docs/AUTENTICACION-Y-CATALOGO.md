# Autenticación, catálogo y credenciales MQTT (fase 4)

- **Estado:** propuesta, para convertir en ADR (`docs/architecture/decisions/`) cuando J la apruebe en el PR.
- **Cierra:** el "ADR de autenticación" pendiente en ADR-004 (login, credenciales MQTT por nodo y su rotación).
- **Relacionados:** ADR-003 (identidad y topics), ADR-004 (esquema y roles), ADR-006 (endurecimiento).

## 1. Login de usuarios

| Pieza | Decisión | Motivo |
|---|---|---|
| Contraseñas | argon2id (`argon2-cffi`, parámetros RFC 9106), mínimo 12 caracteres; rehash automático si cambian los parámetros | Estándar actual; resistente a GPU |
| Token de acceso | JWT HS256, 15 min, con `iss`, `aud`, `sub`, `jti`, `typ=access`; `Authorization: Bearer` | Sin estado y corto |
| Refresh | Secreto opaco de 256 bits; en BD solo su SHA-256 (`auth_refresh_tokens`), 30 días | Un volcado de la BD no permite suplantar a nadie |
| Rotación | Cada `/auth/refresh` marca el token como usado y emite otro de la misma familia | Ventana de robo mínima |
| Reutilización | Presentar un refresh ya usado o revocado revoca **toda la familia** y genera `REFRESH_TOKEN_REUSE` (CRITICAL) | Detecta robo de tokens |
| Revocación inmediata | Cada petición relee `users.is_active`; desactivar o cambiar la contraseña revoca los refresh | Un acceso no sobrevive a la baja |
| Fuerza bruta | 10 fallos por email en 15 min → 429 con `Retry-After`; contado desde `audit_events` | Sin estado en memoria: funciona con varias réplicas |
| Usuario inexistente | Mismo mensaje y tiempo similar (hash de referencia) | No revela qué emails existen |

## 2. Autorización

- `platform_admins`: publica tipos de dispositivo, crea tenants y usuarios; cuenta como `owner` en todos los tenants.
- Por tenant (`tenant_members`): `viewer` (leer) < `operator` (alta y edición de nodos, credenciales MQTT, eventos administrativos) < `owner` (bajas, miembros, nombre del tenant).
- Un recurso de otro tenant responde **404**, no 403: no se filtra su existencia.
- Un tenant nunca se queda sin `owner`.

## 3. Identidad de nodos (innegociable)

Además de las comprobaciones de la API, la migración `api_0001` añade triggers que lo garantizan en la BD aunque la API tuviera un bug:

- `node_id`, `tenant_id`, `device_type_id`, `initial_boot_counter` y `created_at` no cambian nunca.
- Un nodo no se borra (`DELETE` y `TRUNCATE` prohibidos); la baja (`retired`) es definitiva y fija `retired_at` con el reloj del servidor.
- Un `node_id` no se reutiliza ni en otro tenant (clave primaria global).
- Solo cambian `alias` y `device_type_version` (dentro del mismo tipo, ADR-003 §7), y cada cambio queda en `audit_events` con antes y después.
- `tenants` y `users` tampoco se borran ni cambian de identificador.

La API no tiene permiso de escritura sobre `raw_messages`, `observations` ni `node_state` (ADR-004 §6); los tests lo comprueban conectando con el rol `iot_api`.

## 4. Credenciales MQTT por nodo

- Usuario MQTT = client ID = `node_id`. Contraseña aleatoria de 256 bits que se muestra **una sola vez** (al registrar el nodo o al rotar); en BD solo su hash argon2id.
- ACL derivada de ADR-003 §2: publica en `iot/v1/{tenant}/{node}/telemetry` y `/status`; se suscribe solo a `/ack` y `/config`.
- Una sola credencial activa por nodo (índice único parcial); rotar revoca la anterior (`ROTATED`); dar de baja el nodo la revoca (`NODE_RETIRED`). El historial no se borra.
- **Pendiente:** sincronizar las credenciales con el broker. HiveMQ Cloud (ADR-002) gestiona usuarios en su consola/API y no lee nuestra BD; Mosquitto necesita su fichero `passwd` (PBKDF2-SHA512) o un plugin de autenticación. Propuesta: un comando de provisión que se ejecute al emitir/rotar (HiveMQ Cloud API) o un plugin HTTP de autenticación contra un endpoint interno, en un ADR propio. La API sigue sin suscribirse a MQTT (AGENTS.md §7.6).

## 5. Auditoría

Todo cambio administrativo escribe en `audit_events` en la **misma transacción** que el cambio (`actor_type='user'`, `actor_id=user_id`): `USER_CREATED`, `USER_UPDATED`, `TENANT_CREATED`, `TENANT_UPDATED`, `MEMBER_ADDED`, `MEMBER_ROLE_CHANGED`, `MEMBER_REMOVED`, `DEVICE_TYPE_VERSION_PUBLISHED`, `NODE_REGISTERED`, `NODE_UPDATED`, `NODE_RETIRED`, `MQTT_CREDENTIAL_ISSUED`, `MQTT_CREDENTIAL_REVOKED`. Y de sesión: `LOGIN_SUCCEEDED`, `LOGIN_FAILED`, `LOGIN_THROTTLED`, `REFRESH_TOKEN_REUSE`, `LOGOUT`, `PASSWORD_CHANGED`, `PLATFORM_ADMIN_BOOTSTRAPPED`. Nunca se guardan contraseñas ni tokens.

## 6. Tipos de dispositivo

- Catálogo global; solo administradores publican.
- `data_schema` debe ser JSON Schema 2020-12 válido con `type: object`, ≤ 256 KiB.
- Versión publicada = última + 1 (409 si no), con bloqueo consultivo por tipo; un esquema idéntico al anterior se rechaza.
- `schema_sha256` = SHA-256 de la forma canónica JCS (RFC 8785), el mismo método que la huella de ADR-003.

## 7. Migraciones

La API tiene su propia cadena Alembic (`backend/migrations`, tabla `alembic_version_api`), que se aplica **después** de la del worker y comprueba al empezar que `0001` y `0002` están aplicadas. Así no se modifica `worker/` y cada componente versiona lo suyo. Sus objetos pasan a ser de `iot_migrator` (ADR-006 §2).
