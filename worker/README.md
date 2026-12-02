# worker/

Consumidor MQTT de ingesta. **Sin implementar todavía.**

## Responsabilidad

Recibir cada mensaje de los nodos y guardarlo en PostgreSQL sin perder ni duplicar observaciones. Es el único componente que se suscribe a MQTT.

## Comportamiento requerido

1. Conexión con **client ID estable** por réplica (`MQTT_CLIENT_ID`) y **sesión persistente** (MQTT 5: `clean_start=false` con `session_expiry_interval`; MQTT 3.1.1: `clean_session=false`).
2. Suscripción **compartida** con **QoS 1**: `$share/${MQTT_SHARED_GROUP}/${MQTT_TOPIC}`.
3. **ACK manual**: desactivar el auto-ACK del cliente y enviar el `PUBACK` **solo después del `COMMIT`** en PostgreSQL. Si falla la transacción, no se confirma y el broker reentrega.
4. **Idempotencia**: la clave `(node_id, boot_counter, sample_sequence)` es única; un reenvío se registra como duplicado.
5. Guardar el **payload original** íntegro. Un JSON inválido se guarda como rechazo, no se descarta en silencio.
6. Clasificar cada observación como NEW / DUPLICATED / GAP / OUT_OF_ORDER (lógica validada en E-NOSE).

## Estructura prevista

```text
worker/
├── pyproject.toml
├── src/worker/
│   ├── main.py          arranque y señales
│   ├── config.py        lectura de variables de entorno
│   ├── mqtt_client.py   conexión, suscripción compartida, ACK manual
│   ├── contract.py      validación del mensaje genérico
│   └── persistence.py   transacción en PostgreSQL e idempotencia
└── tests/
```

La librería cliente (por ejemplo `paho-mqtt` 2.x con `manual_ack=True`, o `aiomqtt`) se elegirá en la primera tarea de implementación.

Referencias: [ADR-001](../docs/architecture/decisions/ADR-001-arquitectura-de-ingesta.md), [análisis del código E-NOSE](../docs/legacy-enose/ANALISIS_CODIGO_E-NOSE.md).
