# ADR-005: Clasificación de los mensajes `status` aceptados

- **Estado:** aceptada
- **Fecha:** 2026-12-02
- **Decide:** J
- **Complementa:** [ADR-004](ADR-004-esquema-postgresql.md) §3 y §8 (sin modificar su DDL), [ADR-003](ADR-003-contrato-del-mensaje.md) §8

## Contexto

ADR-004 exige en `raw_messages` que toda fila `ACCEPTED` tenga `classification` no nula:

```sql
CHECK ((validation_status = 'ACCEPTED') = (classification IS NOT NULL))
```

pero las clasificaciones (`NEW`, `GAP`, `OUT_OF_ORDER`, `DUPLICATED`, `IDENTITY_CONFLICT`) describen **observaciones**, y ADR-003 §8 establece que los mensajes `status` (estado y Last Will) **no son observaciones** ni consumen `sample_sequence`. El esquema no dice qué clasificación lleva un `status` válido. La alternativa de añadir una clasificación `STATUS` cambiaría el esquema de ADR-004.

## Decisión

Un mensaje `status` que pasa la validación del contrato se guarda así:

| Columna de `raw_messages` | Valor |
|---|---|
| `validation_status` | `ACCEPTED` |
| `classification` | `NEW` |
| `observation_id` | `NULL` (nunca se crea observación) |
| `node_id`, `boot_counter` | los del payload |
| `sample_sequence` | `NULL` |

Además:

- No se toca `node_state`.
- Se registra un evento `STATUS_RECEIVED` (INFO) en `audit_events` con el `data` del mensaje.
- En el código, el valor sale de una única constante (`STATUS_CLASSIFICATION`) que referencia este ADR.

## Consecuencias

- El esquema de ADR-004 no cambia.
- Para distinguir un `status` de una observación nueva en `raw_messages` hay que usar el topic (`…/status`) o `observation_id IS NULL`, no solo `classification`. Las consultas de integridad (pérdidas, duplicados) deben filtrar por topic de telemetría o partir de `observations`.
- Si más adelante se necesita una clasificación propia, se añade con un ADR y una migración nueva (por ejemplo `STATUS` en el CHECK), y se reclasifica con eventos, nunca editando filas.
