# ADR-007: Usar el clúster gratuito de HiveMQ Cloud (Serverless) con mitigaciones medidas

- **Estado:** aceptada por J el 2026-12-02 ("aprobado, pero hivemq versión gratis"); pendiente de revisión en el PR
- **Fecha:** 2026-12-02
- **Decide:** J
- **Complementa:** [ADR-002](ADR-002-broker-hivemq-cloud-y-migracion-a-mosquitto.md) (sin modificar su texto). Se apoya en [T2.1 límites de HiveMQ Cloud](../../resultados/T2.1-limites-hivemq-cloud.md) y [T2.8 banco de resiliencia](../../resultados/T2.8-banco-de-resiliencia.md).

## Contexto

ADR-002 eligió HiveMQ Cloud sin fijar el plan. T2.1 revisó la documentación pública y T2.8 midió el worker:

- El plan gratuito (Serverless) ya no admite clústeres nuevos, pero el clúster de J ya existe y sigue activo.
- Las únicas cifras públicas del plan gratuito son de 2022 (foro de HiveMQ): **1 000 mensajes de cola por sesión**, 100 conexiones, 3 días de expiración de sesión, 5 MB por mensaje, 10 MB/s y **10 GB de tráfico**. No tiene SLA y es multi-inquilino.
- No está documentado si una suscripción `$share` de una sesión persistente sobrevive a un reinicio del broker. En Mosquitto no sobrevive, y T2.8 midió 305 de 830 observaciones perdidas con 45 s de broker caído.
- El worker guarda ≈257 msg/s por réplica y ≈464 con dos.

## Decisión

1. **Producción y pruebas usan el clúster gratuito de HiveMQ Cloud que J ya tiene.** Host, puerto, TLS y credenciales siguen por configuración (ADR-002 §2); no hay nada propio del plan en el código.
2. Se aceptan los riesgos R7-R10 de abajo con las mitigaciones M1-M5, y se migra cuando se cumpla cualquier criterio de la sección "Criterios de migración".

## Riesgos aceptados

| # | Riesgo | Cifra |
|---|---|---|
| R7 | **Cola de 1 000 mensajes por sesión.** Si el worker no consume, el broker descarta lo que pase de 1 000 **después** de confirmar el PUBACK al nodo: pérdida silenciosa, el mismo modo de fallo del paper. | 1 000 / (N × 60) minutos: **3,3 min** con 5 nodos a 1 Hz, **20 s** con 50. El paper exigía 5 min con 5 nodos: **no se cumple**. |
| R8 | **Cuota de tráfico.** Si los 10 GB son mensuales y cuentan entrada y salida, un mensaje v1 de unos 515 bytes en el cable cuenta dos veces (nodo → broker → worker). | 5 nodos a 1 Hz ≈ **13 GB/mes**, por encima de 10 GB; 50 nodos ≈ 133 GB/mes. Con 10 GB caben unos 3,7 nodos a 1 Hz. |
| R9 | **`$share` tras un reinicio o mantenimiento del broker**, sin documentar. Si se pierde como en Mosquitto, lo publicado hasta la resuscripción del worker (backoff de hasta 30 s) se confirma y se descarta. | Hasta 30 s × N mensajes por reinicio. |
| R10 | **Sin SLA, multi-inquilino y plan retirado para altas nuevas.** HiveMQ puede cambiar o cerrar el plan. | — |

## Mitigaciones

- **M1. Dos réplicas del worker siempre activas**, con client ID estable y la misma suscripción `$share` (ya soportado por T2.7). Con 5 nodos, una réplica tiene 50 veces la capacidad necesaria; la segunda está para que una caída o un despliegue no dejen la cola sin consumidor. Se despliegan de una en una. *Por verificar en el clúster:* en Mosquitto una réplica caída retiene su parte de la cola (hallazgo 3 de T2.8); si HiveMQ hace lo mismo, esa parte está limitada por los 1 000 mensajes de su sesión y M2 debe vigilar cada réplica.
- **M2. Alerta si el worker no consume.** Un proceso externo al worker (tarea nueva) comprueba cada 15 s, por tenant, que `max(observations.persisted_at)` no tenga más de 30 s cuando algún nodo publica (`node_state.last_seen_at` reciente, o estado `online` por LWT), y que haya un `WORKER_CONNECTED` sin su `WORKER_DISCONNECTED` posterior por réplica. Con 5 nodos el margen hasta R7 es de 3,3 min, así que la alerta debe llegar al minuto. El canal (correo u otro) lo decide J; Telegram sigue fuera del alcance.
- **M3. Backlog local del firmware.** Cubre cortes de red del nodo y caídas del broker antes del PUBACK (T2-T4 de T2.8: 0 pérdidas). **No** cubre R7 ni R9: el nodo borra la muestra al recibir el PUBACK, y el descarte ocurre después. Para que sea una segunda red de verdad haría falta que el nodo conserve en flash las últimas K muestras ya confirmadas y que el servidor pida las que falten al detectar un `GAP` (topic de comando nuevo). El nodo de referencia tiene hoy 64 ranuras en ESP32 (64 s a 1 Hz). Queda como propuesta; necesita su propio ADR.
- **M4. Medir los límites reales antes de conectar nodos.** Con dos usuarios MQTT del clúster, pasar el banco de T2.8 (escenario `worker-down` y una prueba de llenado de cola) contra el clúster de J, y leer en la consola el tráfico consumido. Confirma o corrige R7, R8 y R9. El banco necesita poder apuntar a un broker externo con TLS (cambio pequeño en `worker/bench/infra.py`).
- **M5. Detectar lo que se pierda.** `missing_sequences` y los eventos `SEQUENCE_GAP_DETECTED` ya muestran los huecos; el informe operativo debe listarlos por nodo para que una pérdida por R7 o R9 no pase inadvertida.

## Criterios de migración

Se migra a HiveMQ Cloud Starter (cola de 10 000 por cliente y 500 000 por suscripción compartida, 1 MB/s, desde unos 250 USD al mes) o a EMQX autogestionado (tras pasar el banco completo, incluido `broker-down`) en cuanto ocurra **cualquiera** de estas condiciones:

1. M4 mide una cola menor de lo necesario para el tiempo de recuperación objetivo (5 min con los nodos previstos), o cualquier pérdida en `worker-down`.
2. La consola muestra más del 70 % de la cuota de tráfico consumida antes de fin de mes, o los nodos previstos superan la cuota calculada (R8).
3. Una alerta de M2 dura más de la mitad del margen de R7, o aparece un hueco en `missing_sequences` sin causa en el nodo.
4. Se necesitan más de 90 conexiones (100 menos el worker y margen).
5. HiveMQ anuncia el cierre o un cambio de condiciones del plan.
6. Empieza una campaña cuyos datos vayan a publicarse (paper o informe metrológico): la pérdida silenciosa de R7 o R9 no es aceptable ahí.

Mosquitto (destino final de ADR-002) solo con un cambio del worker que cierre la pérdida de `$share` tras reinicio (hallazgo 1 de T2.8).

## Consecuencias

- Coste de broker cero mientras dure el plan.
- El margen ante una caída del worker es de minutos, no de horas: M1 y M2 son obligatorias, no opcionales.
- Antes de M4, las cifras de R7 y R8 son de 2022 y pueden haber cambiado; el ADR se revisa con lo que mida M4.

## Datos que solo están en la consola de J

- Plan y límites vigentes del clúster (cola, tráfico mensual y consumo actual).
- Dos usuarios MQTT para M4 (uno para el worker y otro para los nodos de prueba).
