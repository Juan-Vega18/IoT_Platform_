# ADR-010: Capacidad sostenida de 500 msg/s por réplica

- **Estado:** Aceptado
- **Fecha:** 2026-12-03
- **Complementa:** [ADR-004](ADR-004-esquema-postgresql.md) (objetivo de 500 msg/s), [ADR-009](ADR-009-suscripcion-exclusiva-y-lotes.md) (lotes por transacción y modo exclusivo).
- **Evidencia:** [T2.8b, reinicio del broker y capacidad](../../resultados/T2.8b-reinicio-broker-y-capacidad.md), sección "Qué limita ahora".

## Contexto

T2.8b midió 482 msg/s de media por réplica (448 a 516, 5 ejecuciones) frente al objetivo de 500 msg/s de ADR-004. La espera ya no es la red: la limitan PostgreSQL (triggers de inmutabilidad, índices y JSONB por fila) y Mosquitto, que con `max_inflight_messages 100` solo entrega 100 mensajes sin confirmar, lo que obliga a un ciclo de parada y espera por lote. Además, las escrituras diferidas del lote (`raw_messages.observation_id`, `node_state`, `audit_events`) se envían fila a fila, dejando capacidad sin usar.

## Opciones comparadas

| Opción | Qué gana | Invariante metrológico en riesgo |
|---|---|---|
| **1. Escrituras diferidas por conjunto con `unnest`**, calculando `node_state` en memoria por nodo antes del COMMIT | Reduce viajes a PostgreSQL y coste por fila en las escrituras que la clasificación no lee; ataca el cuello actual de BD. | **Auditoría en orden** y **clasificación**: el estado en memoria debe ser idéntico al que produciría la secuencia fila a fila. **Identidad** `(node_id, boot_counter, sample_sequence)` se mantiene si la inserción conserva el orden lógico del lote. |
| **2. Confirmar por tramos (COMMIT y ACK cada N mensajes)** | Reduce el tamaño de la transacción y permite soltar antes parte del lote; puede bajar latencia y presión en BD. | **ACK solo tras COMMIT y en orden**: un tramo confirmado no puede deshacerse si falla el siguiente; un fallo a mitad obliga a reentrega parcial y complica la atomicidad del lote. Alto riesgo si no se delimita con cuidado. |
| **3. Encadenar transacciones en pipeline en la misma conexión** | Aprovecha el tiempo de espera de PostgreSQL enviando la siguiente transacción sin cortar el ciclo de ida y vuelta. | **ACK solo tras COMMIT y en orden**: el ACK de cada lote debe esperar el COMMIT de ese mismo lote; el pipeline no puede confirmar fuera de orden. **Clasificación** y **auditoría** se preservan si cada transacción mantiene sus cerrojos y orden. |
| **4. Subir `max_inflight` del broker** | Rompe el techo de 100 mensajes en vuelo que impone Mosquitto y permite lotes o ventanas mayores. | **ACK solo tras COMMIT y en orden**: más mensajes en vuelo aumentan la ventana de reentrega ante caída. No toca **identidad**, **clasificación**, **payload crudo** ni **auditoría**, pero depende de configuración del broker (en HiveMQ Cloud puede no ser controlable). |
| **5. Más réplicas repartidas por tenant** | Escala la capacidad total sin exigir más rendimiento a una réplica; ya previsto por ADR-009. | **Identidad** `(node_id, boot_counter, sample_sequence)`: el reparto debe garantizar que un nodo no quede atendido por dos grupos. **ACK tras COMMIT**, **clasificación**, **payload crudo** y **auditoría** se conservan si cada grupo mantiene sesión exclusiva y cerrojo propios. |

## Decisión

Se adoptan la **opción 1** y la **opción 2**. No se adoptan la opción 3 ni la
opción 4 por ahora.

1. **Escrituras diferidas por conjunto (opción 1).** Las escrituras que la
   clasificación no lee se envían juntas antes del COMMIT:
   - los enlaces `raw_messages.observation_id` con un `UPDATE` y `unnest`;
   - `node_state` se calcula en memoria por nodo reproduciendo la condición del
     UPSERT (saltar si mismo `boot_counter` y `sample_sequence <=` el último;
     saltar un `boot_counter` anterior salvo `LIVE`) y se hace **un único upsert
     por nodo**;
   - `audit_events` en un `INSERT ... SELECT` sobre `unnest` con
     `WITH ORDINALITY ... ORDER BY pos`, para conservar el orden de generación.

   La identidad `(node_id, boot_counter, sample_sequence)`, la clasificación y
   la auditoría quedan igual que en la escritura fila a fila.

2. **COMMIT y ACK por tramos de 75 mensajes (opción 2).** Con
   `INGEST_ACK_CHUNK=75`, cada tramo se guarda en su propia transacción y el
   worker confirma sus mensajes **después del COMMIT y en orden**. Mientras se
   escribe un tramo, el broker repone crédito para el siguiente; la ventana de
   100 mensajes sin confirmar deja margen para 75. Si un tramo falla, no se
   confirma ninguno de sus mensajes y el broker los reentrega; los tramos ya
   confirmados no se deshacen y la idempotencia absorbe la reentrega parcial.

3. **Ajustes nuevos por defecto:** `INGEST_SET_FLUSH=true` e
   `INGEST_ACK_CHUNK=75`. El resto de valores de ADR-009 se mantienen.

4. **Opciones descartadas por ahora:**
   - **Opción 3 (encadenar transacciones en pipeline):** por complejidad y
     riesgo al fallar un tramo.
   - **Opción 4 (subir `max_inflight`):** porque HiveMQ Cloud fija su propio
     límite. Queda configurable en el banco con `BENCH_MQTT_MAX_INFLIGHT`, sin
     cambiar el valor por defecto 100 ni `infra/mosquitto/mosquitto.conf`.

## Resultados

Medido en una Mac Apple M1 (8 núcleos, 8 GB; Docker Desktop con 8 vCPU y 4 GB)
con el escenario `saturation` (50 nodos a 20 Hz, 60 s, una réplica, modo
exclusivo): de **611,49 msg/s** antes (rama de ADR-009) a **733,62** y
**691,17 msg/s** después, ambos PASS, sin pérdidas y con clasificación igual al
oráculo. La media después es **712 msg/s (+16 %)**. El detalle, la validación
(333 pruebas en verde, 1 xfail ya existente, ruff y mypy limpios) y el entorno
están en [T2.8c](../../resultados/T2.8c-capacidad-500-msg-s.md).

La cifra de 482 msg/s de T2.8b se midió en otra máquina (nube, 4 vCPU Xeon
compartidas) y no es comparable directamente. En esta Mac ya se superaban los
500 msg/s antes del cambio; el cambio da más margen. Queda medir en la máquina
de producción y con HiveMQ Cloud.

## Consecuencias

- La capacidad de una réplica supera los 500 msg/s de ADR-004 en el entorno
  medido, con margen; el escalado sigue siendo por tenant (ADR-009).
- La atomicidad pasa a ser **por tramo**, no por lote completo: un fallo después
  de confirmar un tramo deja ese tramo persistido y confirmado, y el resto se
  reentrega. Es aceptable porque la identidad es única y los duplicados se
  registran como tales.
- `INGEST_SET_FLUSH` e `INGEST_ACK_CHUNK` se pueden desactivar por entorno para
  volver al comportamiento anterior.
- Implementación: Codex (`gpt-6.2-sol`). Documentos: OpenCode (`big-pickle`).
  Revisión y mediciones: Claude.