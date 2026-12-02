# ADR-002: Broker MQTT: HiveMQ Cloud primero, migración a Mosquitto después

- **Estado:** propuesta (pendiente de aprobación de J en el PR)
- **Fecha:** 2026-12-02
- **Decide:** J
- **Modifica:** ADR-001, punto 1 ("broker propio"). El resto de ADR-001 sigue vigente.
- **Relacionados:** [ADR-003](ADR-003-contrato-del-mensaje.md) (topics), [ADR-004](ADR-004-esquema-postgresql.md) (ACK tras `COMMIT`)

## Contexto

ADR-001 dejó abierta la elección entre EMQX y Mosquitto. J decidió el 2026-12-02 **empezar con HiveMQ Cloud** (el broker que ya usó E-NOSE, sin infraestructura que operar) y **migrar después a Mosquitto** propio. Para que esa migración sea un cambio de configuración y no una reescritura, el worker y el firmware no pueden depender de nada propio de HiveMQ.

La plataforma es **metrológica**: una observación perdida en el broker no se recupera nunca. El paper (INFONOR 2026, §3.1 y §6) documentó 339 muestras perdidas en 5 minutos de backend caído. QoS 1 con sesión persistente cierra esa brecha **solo si el broker conserva la cola del worker** mientras está caído. Por eso el límite de cola del broker es parte del presupuesto de integridad, no un detalle operativo.

## Decisión

### 1. HiveMQ Cloud como broker inicial

- Se usa HiveMQ Cloud (plan gratuito *Serverless*) durante el desarrollo y las pruebas con nodos reales.
- Conexión solo por **TLS** (puerto 8883) con verificación del certificado del servidor; nunca por el puerto sin cifrar.
- Protocolo **MQTT 5** preferido (expiración de sesión explícita y códigos de motivo); MQTT 3.1.1 con `clean_session=false` como alternativa para firmware que no soporte 5.

### 2. Agnosticismo del broker (obligatorio)

El worker, el firmware de referencia y los tests solo hablan **MQTT estándar**. Prohibido:

- usar el SDK, la API REST o extensiones propietarias de HiveMQ en el código de la plataforma;
- incluir `hivemq` en nombres de módulos, clases o variables (E-NOSE lo hacía con `hivemq_api/`);
- depender de comportamiento no estándar (por ejemplo, del formato de los client ID que genera la consola).

Toda la conexión sale de configuración:

| Variable | Ejemplo HiveMQ Cloud | Ejemplo Mosquitto local |
|---|---|---|
| `MQTT_HOST` | `<cluster>.s1.eu.hivemq.cloud` | `localhost` |
| `MQTT_PORT` | `8883` | `1883` (local) / `8883` (producción) |
| `MQTT_TLS` | `true` | `false` (local) / `true` (producción) |
| `MQTT_CA_FILE` | vacío (CA del sistema) | ruta al CA propio |
| `MQTT_PROTOCOL` | `5` | `5` |
| `MQTT_USERNAME` / `MQTT_PASSWORD` | credencial del worker | credencial del worker |
| `MQTT_CLIENT_ID` | `worker-1` (estable por réplica) | igual |
| `MQTT_SESSION_EXPIRY_SECONDS` | máximo que permita el plan | `604800` |
| `MQTT_SHARED_GROUP` | `ingesta` | `ingesta` |

Los nombres concretos los fija la tarea de configuración de la fase 2 (ver [FASE-2-TAREAS.md](../../plan/FASE-2-TAREAS.md)); el `.env.example` actual se mantiene y se amplía en un archivo nuevo si hace falta.

### 3. Mosquitto local desde el día uno para tests

Los tests de integración del worker corren contra **Mosquitto local** (`infra/docker-compose.yml`, perfil `mosquitto`, ya existente). Así cada test de CI demuestra que el worker funciona fuera de HiveMQ, y la migración final queda probada de forma continua.

### 4. Criterios para migrar a Mosquitto

Se migra en cuanto se cumpla **cualquiera** de estos puntos:

1. Empieza una **campaña de medición real** cuyos datos vayan a publicarse o analizarse (ver riesgo R1).
2. Se superan ~50 nodos o el 70 % del tráfico mensual del plan.
3. Se necesita ACL por dispositivo que el plan gratuito no ofrezca.
4. Se mide en pruebas una pérdida de mensajes atribuible al límite de cola.

### 5. Procedimiento de migración (resumen)

1. Desplegar Mosquitto con TLS, `persistence true`, `max_queued_messages` dimensionado (ver R1) y ACL por dispositivo.
2. Dar de alta las credenciales de nodos y worker (generadas por la plataforma, no a mano).
3. Arrancar una réplica del worker contra Mosquitto **en paralelo** con la de HiveMQ; la idempotencia de ADR-004 absorbe los duplicados.
4. Cambiar `MQTT_HOST`/`MQTT_PORT`/`MQTT_CA_FILE` en los nodos por lotes (por OTA o reflasheo).
5. Cuando la cola del worker en HiveMQ esté vacía y ningún nodo publique allí durante 24 h, apagar la réplica de HiveMQ.
6. Registrar en `audit_events` el cambio de broker (`BROKER_CHANGED`) y guardar en cada recepción el broker de origen (`raw_messages.broker_id`, ADR-004), para que la trazabilidad muestre por qué broker entró cada observación.

## Riesgos

| # | Riesgo | Impacto | Mitigación |
|---|---|---|---|
| **R1** | **Límite de cola de la sesión persistente** del plan gratuito. La base de conocimiento de HiveMQ reporta un límite del orden de **1 000 mensajes por sesión** en Serverless ([HiveMQ, "Data retention for a persistent session seems to be limited to 1,000 records"](https://hivemq.atlassian.net/wiki/spaces/HCSP/pages/2566684704/Data+retention+for+a+persistent+session+seems+to+be+limited+to+1+000+records)). La cola es **del worker** (o del grupo compartido), no de cada nodo: con 5 nodos a 1 Hz, 1 000 mensajes son ~3,3 min de worker caído; con 50 nodos, ~20 s. Pasado el límite, el broker descarta y **los nodos ya recibieron PUBACK**, así que no reenvían. | **Pérdida silenciosa de observaciones**, el mismo fallo que el paper documentó | Verificar el límite real en la consola antes de la primera prueba. Dos réplicas del worker como mínimo. Alertar si el worker lleva >60 s desconectado. Detectar la pérdida como `GAP` (ADR-004) para que nunca sea silenciosa en la BD. **No usar el plan gratuito para campañas reales** (criterio 4.1). A medio plazo, ACK de aplicación al nodo (ver "Pendiente"). |
| R2 | Cupo de tráfico mensual (10 GB/mes en Serverless según la documentación pública de HiveMQ) | El broker deja de aceptar tráfico | Medir bytes por mensaje en la fase 2; con payloads de ~3 KB a 1 Hz, 5 nodos publican ~39 GB/mes (y el broker cuenta también la entrega al worker): **ya excede el cupo**. Ajustar frecuencia de prueba o migrar antes. |
| R3 | Límite de conexiones (100 en Serverless) | Tope de nodos | Criterio 4.2. |
| R4 | Expiración máxima de sesión y soporte de suscripción compartida en el plan | Si no hay `$share`, varias réplicas duplican consumo; si la sesión expira pronto, se pierde la cola | Verificarlos en la primera tarea de infraestructura. Sin `$share`, operar con **una sola réplica** en HiveMQ (la idempotencia hace seguro el doble consumo, pero duplica carga). |
| R5 | ACL limitada por plan ([HiveMQ, opciones de control de acceso por plan](https://docs.hivemq.com/hivemq-platform/connect/access-management-options-per-cloud-plan.html)) | Un nodo comprometido podría publicar en topics ajenos | El worker verifica siempre que el topic, la credencial y `node.id` del payload coincidan (ADR-003); lo que no coincida se guarda como rechazado. |
| R6 | Dependencia de un servicio externo sin SLA en el plan gratuito | Caídas fuera de nuestro control | Firmware con backlog local (como E-NOSE) y migración según §4. |

> Las cifras de R1 a R4 son las publicadas por HiveMQ a la fecha y **deben comprobarse en la consola del clúster** en la tarea T2.1; si difieren, se actualiza este ADR con un ADR nuevo que lo modifique.

## Consecuencias

- La primera fase es rápida (sin operar broker) pero **no apta para datos de campaña**: se acepta conscientemente como entorno de desarrollo.
- Mosquitto queda probado en CI desde el principio, así que la migración es de configuración.
- Al no usar EMQX, se pierde su dashboard; la observabilidad de la cola se cubre con métricas del worker y `$SYS` de Mosquitto.

## Pendiente

- **ACK de aplicación al nodo**: el worker publica en `…/ack` la identidad persistida y el nodo solo borra su backlog local al recibirla. Cierra R1 de raíz (el PUBACK deja de ser la señal de borrado). Se decidirá en un ADR propio; el contrato de ADR-003 ya reserva el topic.
