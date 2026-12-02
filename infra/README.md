# infra/

Infraestructura local para desarrollo: un broker MQTT y PostgreSQL.

| Servicio | Imagen | Puerto local | Perfil |
|---|---|---|---|
| PostgreSQL | `postgres:16` (o `timescale/timescaledb:latest-pg16`) | 5432 | siempre |
| Mosquitto | `eclipse-mosquitto:2` | 1883 | `mosquitto` |
| EMQX | `emqx/emqx:5.8` | 1883, 18083 (dashboard) | `emqx` |

Los puertos se publican solo en `127.0.0.1`.

## Arranque con Mosquitto

```bash
cp ../.env.example ../.env    # y cambia las contraseñas
# Crea el archivo de contraseñas (queda fuera de Git)
touch mosquitto/passwd
docker run --rm -v "$PWD/mosquitto:/m" eclipse-mosquitto:2 \
  mosquitto_passwd -b /m/passwd worker '<contraseña del worker>'
docker compose --env-file ../.env --profile mosquitto up -d
```

Añade una línea por usuario (worker y cada nodo) con `mosquitto_passwd -b`.

## Arranque con EMQX

```bash
docker compose --env-file ../.env --profile emqx up -d
```

Configura la autenticación de usuarios en el dashboard (`http://localhost:18083`).

## Por qué esta configuración

- **Persistencia en disco** del broker: las sesiones persistentes y las colas QoS 1 sobreviven a un reinicio.
- **Sin acceso anónimo**: cada nodo y cada réplica del worker tienen credenciales propias.
- **Suscripción compartida** (`$share/ingesta/nodes/+/telemetry`): ambos brokers la soportan, para repartir la carga entre réplicas del worker.

La elección final entre EMQX y Mosquitto está abierta en [ADR-001](../docs/architecture/decisions/ADR-001-arquitectura-de-ingesta.md).

## Pendiente

- Servicios `backend` y `worker` en el compose cuando tengan Dockerfile.
- TLS (puerto 8883) y ACL por dispositivo.
- Esquema inicial de la base de datos (migraciones).
