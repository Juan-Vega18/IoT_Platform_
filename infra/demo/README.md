# Demo completa

Toda la plataforma en un `docker compose`, con datos que recorren el camino real:

```text
nodos simulados ──MQTT QoS 1──▶ Mosquitto ──$share──▶ worker ──COMMIT──▶ PostgreSQL ◀── API ◀── interfaz (nginx)
(worker/bench/simulator.py)                          (ACK tras COMMIT)                   /api/v1   :8080
```

```bash
docker compose -f infra/demo/docker-compose.demo.yml up --build
```

Abre <http://localhost:8080> y entra con `demo@lab.example.org` / `demo-metrologia`.

Para apagar: `docker compose -f infra/demo/docker-compose.demo.yml down` (con `-v` se borran también los datos y el estado de los nodos).

**Solo para demostración**: las contraseñas del compose son públicas, el broker es anónimo y nada va cifrado. Solo se publica `127.0.0.1:8080` en el anfitrión.

## Servicios

| Servicio | Qué hace |
|---|---|
| `red` | Dueño del espacio de red que comparten todos; publica el puerto 8080 |
| `postgres` | PostgreSQL 16, escucha en `127.0.0.1` |
| `mosquitto` | Mosquitto 2, escucha en `127.0.0.1:1883`, sesiones persistentes en volumen |
| `preparar` | Migraciones del worker y de la API, logins de servicio (`iot_worker_demo ∈ iot_worker`, `iot_api_demo ∈ iot_api`), tipos de dispositivo de `docs/contracts/v1` y el administrador. Idempotente; sale al terminar |
| `worker` | `python -m worker`, el de producción, con su propio login de BD |
| `api` | `uvicorn app.main:create_app`, con el login de solo catálogo/lectura |
| `simulador` | [`sembrar.py`](sembrar.py): registra tenant y nodos **por la API** y arranca la flota del banco de resiliencia |
| `web` | La interfaz compilada (`frontend/Dockerfile`) en nginx, que reenvía `/api/` a la API |

Todos comparten la red de `red` y se hablan por `127.0.0.1`. Así el worker arranca sin excepciones a sus guardas: solo acepta MQTT sin TLS y PostgreSQL sin `sslmode` cuando el host es local (ADR-002 §1).

## Qué datos genera

El tenant `lab-demo` con seis nodos `generic-env` v1:

| Nodo | Reloj | Qué le pasa |
|---|---|---|
| `sim-env-01` | NTP | Retiene 3 muestras (hueco → `GAP`), envía 2 tarde (`OUT_OF_ORDER`) y una queda perdida para siempre; publica otra observación con una identidad ya usada (`IDENTITY_CONFLICT`); además le llegan un JSON cortado y bytes no UTF-8 (rechazos) |
| `sim-env-02` | Estimado (+2,5 s) | Pierde la red 45 s y reenvía su backlog como `BACKLOG` al volver |
| `sim-env-03` | Sin reloj | Reenvía una muestra ya confirmada (`DUPLICATED`) y se reinicia sin red (arranque 1) |
| `sim-env-04` | NTP | Se reinicia en línea (arranque 1, secuencia desde 0) |
| `sim-env-05` | — | Registrado y nunca publica («sin datos») |
| `sim-env-06` | — | Dado de baja; lo que publica se rechaza con `NODE_RETIRED` |

También se publica un mensaje de un nodo no registrado (`UNKNOWN_NODE`). El guion dura unos 2,5 minutos; después los cuatro nodos siguen a 1 Hz durante `DEMO_MINUTOS` (240 por defecto) y paran, así que también se ven los estados «atrasado» y «en silencio».

El estado de cada nodo simulado (su `boot_counter` y su backlog) vive en el volumen `simulador-estado`: si reinicias el servicio `simulador`, los nodos arrancan con un `boot_counter` nuevo, como un equipo real tras un corte de luz.

Variables: `DEMO_WEB_PORT` (8080), `DEMO_MINUTOS` (240).

## Comprobar la interfaz contra la demo

```bash
cd frontend && npm install
node scripts/screenshots.mjs shots graphite,paper    # escritorio y móvil; falla si hay errores de consola o 4xx/5xx
```
