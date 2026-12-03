# ADR-009: Suscripción exclusiva con una réplica activa, y lotes por transacción

- **Estado:** propuesta (PR en revisión, pendiente de aprobación de J)
- **Fecha:** 2026-12-02
- **Complementa:** [ADR-001](ADR-001-arquitectura-de-ingesta.md) (sustituye su suscripción `$share` como modo por defecto, sin modificar su texto), [ADR-004](ADR-004-esquema-postgresql.md) (objetivo de 500 msg/s) y [ADR-007](ADR-007-broker-hivemq-cloud-gratuito.md) (cierra R9 y cambia el sentido de M1).
- **Evidencia:** [T2.8b, reinicio del broker y capacidad](../../resultados/T2.8b-reinicio-broker-y-capacidad.md), informes en `worker/bench/reports/adr-009/`.

## Contexto

1. **R9 (ADR-007), pérdida real.** T2.8 midió que, si Mosquitto se reinicia, el worker pierde su suscripción `$share` aunque su sesión persistente se restaura. Los nodos reconectan antes que el worker, publican, reciben PUBACK y borran su backlog; el broker descarta esos mensajes porque nadie está suscrito. Con 45 s de corte se perdieron 305 de 430 observaciones.
2. **Comprobación nueva (2026-12-02)** con `eclipse-mosquitto:2.0.22` y `eclipse-mosquitto:2` (hoy 2.1.4), persistencia activada y una sesión MQTT 5 desconectada:

   | Suscripción del worker | ¿Llega lo publicado tras el reinicio? | PUBACK al nodo |
   |---|---|---|
   | normal `t/+` | **sí**, queda en la cola de la sesión | 0 (éxito) |
   | compartida `$share/g/t/+` | **no**, se descarta | 16 *No matching subscribers* |

   En ambos casos el CONNACK trae `session_present = true`: el worker no puede detectar la pérdida de `$share` mirando la sesión.
3. La especificación MQTT 5 incluye las suscripciones del cliente en el estado de la sesión, pero no aclara el caso de `$share` tras un reinicio, y HiveMQ no documenta qué hace. Una suscripción normal de una sesión persistente es el comportamiento básico que todo broker con sesiones persistentes debe conservar.
4. **Capacidad.** El worker guardaba ≈262 msg/s con una réplica (una transacción y un COMMIT por mensaje). ADR-004 pide 500.

## Opciones comparadas para R9

| Opción | ¿Cierra la pérdida? | Problema |
|---|---|---|
| Resuscribir en cuanto `session_present = false` | **No** | Mosquitto responde `session_present = true` aunque perdió `$share`. |
| Backoff de reconexión corto (p. ej. 1 s) | **No**, la acorta | Los nodos reconectan en ≤2 s y pueden ganar la carrera: siempre queda una ventana. |
| Configurar la persistencia del broker | **No** | Ninguna opción de Mosquitto 2.0/2.1 persiste `$share`; en HiveMQ Cloud no hay acceso a la configuración. |
| Suscripción normal en cada réplica con reparto propio por hash | Sí | Cada réplica recibe **todo** el tráfico: duplica la cuota de ADR-007 (R8), y la sesión de una réplica caída acumula todo hasta los 1 000 mensajes del plan gratuito (R7). |
| Nodo que trate el PUBACK 16 como no entregado | Sí, como segunda red | Cambia firmware y contrato; solo sirve con MQTT 5 y si el broker lo informa. Queda como propuesta aparte. |
| **Suscripción normal, una sola réplica activa con la misma sesión (elegida)** | **Sí** (medido: 0 pérdidas) | La capacidad es la de una réplica; la segunda queda en reserva. |

## Decisión

1. **`MQTT_SUBSCRIPTION_MODE=exclusive` por defecto.** El worker se suscribe a `iot/v1/<tenant>/+/telemetry` y `…/status` **sin** `$share`, con sesión persistente y QoS 1. El broker restaura la suscripción con la sesión y encola lo que llegue mientras el worker reconecta.
2. **Una réplica activa por sesión.** Todas las réplicas usan el mismo client ID MQTT (`MQTT_SESSION_CLIENT_ID`, o `<grupo>-<tenant>` por defecto). Solo conecta la que tiene el cerrojo de PostgreSQL `pg_try_advisory_lock(20261202, hashtext(<client ID>))`; las demás esperan en reserva (`WORKER_STANDBY`) y reintentan cada 0,5 s. Si la activa muere, PostgreSQL libera el cerrojo al cerrarse su conexión, otra réplica lo toma (`WORKER_LEADER`), conecta con el mismo client ID y **hereda la cola** de la sesión.
3. Salvaguardas contra dos réplicas activas:
   - Si la conexión del cerrojo se rompe, la réplica deja de ingerir y sale con error (el orquestador la reinicia y vuelve como reserva o activa).
   - Si el broker la desconecta con *Session taken over* (142), deja de ingerir en vez de reconectar, para no entrar en una guerra de sesiones.
   - Aunque coincidieran un instante, cada mensaje solo se confirma tras su COMMIT; lo reentregado queda como `DUPLICATED`.
4. **`receiver_id`** sigue siendo `MQTT_CLIENT_ID` de cada réplica: la auditoría distingue qué réplica guardó cada mensaje.
5. `MQTT_SUBSCRIPTION_MODE=shared` sigue disponible (es el comportamiento de ADR-001) para un broker que conserve `$share` tras reiniciar y que se haya comprobado con el banco (`broker-down` y `broker-crash` en PASS).
6. **Para escalar** más allá de una réplica se reparte por tenant: cada grupo de réplicas con su `MQTT_TENANT_FILTER` tiene su propia sesión y su propio cerrojo.

## Decisión sobre capacidad

El worker agrupa en **una transacción** los mensajes que ya esperan en su cola local (`INGEST_BATCH_MAX`, nunca espera a llenar el lote), con las mismas garantías:

- **ACK después del COMMIT y en orden de llegada.** Si el lote falla, no se confirma ninguno y el broker los reentrega.
- **Clasificación idéntica a la secuencial**: cada mensaje se clasifica después de insertar los anteriores en la misma transacción (test `test_lote_igual_que_uno_a_uno` con todas las combinaciones, y el oráculo del banco en cada ejecución).
- Los cerrojos por nodo se toman al principio del lote en orden, para que dos réplicas en modo `shared` no se bloqueen mutuamente.
- Payload crudo, `raw_messages` por recepción y auditoría sin cambios.

Optimizaciones que compitieron (función de aptitud: escenario `saturation` del banco, 50 nodos a 20 Hz, sin pérdidas y clasificación igual al oráculo); los valores elegidos son los de la variante ganadora en [T2.8b](../../resultados/T2.8b-reinicio-broker-y-capacidad.md):

- `INGEST_DEFER_WRITES`: el enlace `raw_messages.observation_id`, `node_state` y `audit_events` (que ninguna clasificación lee) se envían juntos al final del lote.
- `INGEST_OVERLAP_CHUNK`: la validación del tramo siguiente del lote corre en otro hilo mientras el actual espera a PostgreSQL.
- `INGEST_COMBINE_INSERTS`: `raw_messages` y `observations` en una sola sentencia.

- `INGEST_BATCH_CLASSIFY`: el lote lee una vez el estado que necesita la clasificación y lo mantiene en memoria (válido porque tiene los cerrojos de sus nodos desde el principio).
- `INGEST_REGISTRY_REUSE_CONNECTION`: el catálogo de nodos usa una conexión persistente en vez de abrir una por consulta.
- `INGEST_PIPELINE`: los INSERT del lote se envían en modo pipeline de PostgreSQL.
- Los cerrojos por nodo del lote se toman en una sola sentencia.

Ganó la combinación de todas (variante U de T2.8b): lote de 100, solape de 50 y el resto activado; son los valores por defecto. **Una réplica pasa de 262 a 482 msg/s de media** (5 ejecuciones, 448 a 516). El objetivo de 500 de ADR-004 se roza pero no se cumple de forma estable en la máquina del banco (4 vCPU compartidas con PostgreSQL, Mosquitto, el simulador y el proxy de Docker). Cada opción se puede desactivar por entorno para volver al comportamiento anterior (`INGEST_BATCH_MAX=1` y las demás a `false`/`0`).

No se usó `synchronous_commit = off` ni nada que confirme al broker antes de que el COMMIT sea durable.

## Consecuencias

- R9 de ADR-007 queda cerrado en Mosquitto (medido) y, con una suscripción normal, no depende de cómo trate HiveMQ `$share`. **Hay que confirmarlo en el clúster de J** con M4 (escenarios `worker-down` y, si HiveMQ lo permite, un reinicio).
- **M1 de ADR-007 cambia de sentido:** las dos réplicas siguen siendo obligatorias, pero la segunda es reserva caliente, no reparto de carga. Ventaja medida: cuando cae la activa, la reserva hereda la cola y nada espera a que vuelva la réplica caída (hallazgo 3 de T2.8 desaparece).
- La capacidad total de un grupo es la de una réplica (≈482 msg/s medidos). Más capacidad exige repartir por tenant o un PostgreSQL con más holgura.
- Riesgo residual: con SIGKILL al broker, Mosquitto guarda su base cada `autosave_interval` (1 s en el banco); lo recibido en ese último segundo podría perderse. Es un riesgo del broker, no del worker; en HiveMQ Cloud depende de su replicación.
- El README de `worker/` (punto 2, suscripción compartida) queda superado por este ADR.
