# ADR-006: Endurecimiento del esquema de PostgreSQL

- **Estado:** propuesta (pendiente de aprobación de J en el PR)
- **Fecha:** 2026-12-02
- **Decide:** J
- **Complementa:** [ADR-004](ADR-004-esquema-postgresql.md) §1, §6 y §8 (sin modificar su texto ni la migración `0001`, que reproduce su DDL)

## Contexto

La revisión del PR de la migración inicial (T2.4) encontró tres huecos en el DDL de referencia de ADR-004 §8, todos reproducidos contra PostgreSQL 16:

| # | Hueco | Efecto |
|---|---|---|
| H1 | Los triggers de inmutabilidad son `BEFORE UPDATE OR DELETE ... FOR EACH ROW`. `TRUNCATE` no los dispara. | El dueño de las tablas puede vaciar `raw_messages`, `observations`, `audit_events` o `device_types` sin error, borrando la evidencia. |
| H2 | ADR-004 §6 dice que solo `iot_migrator` puede desactivar triggers, pero el DDL no fija dueño: las tablas son del login que ejecuta Alembic. | La regla de §6 no se cumple en la práctica. |
| H3 | `GRANT INSERT` de tabla completa permite a `iot_worker` escribir `persisted_at` (y `occurred_at` en `audit_events`) con cualquier valor. | Los tiempos del servidor, que ADR-004 §1.3 define como `clock_timestamp()` del INSERT, se pueden falsificar. |

## Decisión

Una migración nueva, `0002_endurecer_inmutabilidad`, sobre la `0001`:

1. **TRUNCATE prohibido**: trigger `BEFORE TRUNCATE ... FOR EACH STATEMENT` que lanza error en las cuatro tablas inmutables.
2. **Dueño `iot_migrator`**: tablas, vista, secuencias de identidad y funciones pasan a ser de `iot_migrator`. Alembic se ejecuta con el login `iot_migrator` (o uno que sea miembro de él). Solo el dueño o un superusuario puede desactivar triggers, y eso solo se hace dentro de una migración registrada.
3. **Tiempos del servidor forzados**: trigger `BEFORE INSERT ... FOR EACH ROW` que fija `persisted_at := clock_timestamp()` en `raw_messages` y `observations`, y `occurred_at := clock_timestamp()` en `audit_events`, ignorando el valor enviado. `server_received_at` no se toca: lo captura el worker en el callback MQTT (ADR-004 §1.3).

### Despliegue

- **Primera instalación** (`0001` y `0002`): la ejecuta un superusuario o el dueño de la base de datos. `iot_migrator` sin privilegios adicionales no puede crear los roles ni comentar sobre ellos (`0001`) ni transferir objetos que pertenecen a otro rol (`0002`). Comprobado contra PostgreSQL 16 en la validación.
- **Migraciones posteriores**: se ejecutan con el login `iot_migrator` (o un miembro de él).
- **Ventana sin ingesta**: `0002` toma bloqueos `ACCESS EXCLUSIVE` para crear triggers y cambiar dueños. Con el worker activo puede producirse un interbloqueo (`40P01`, reproducido) y PostgreSQL revierte la migración. Se aplica con el worker detenido; no se pierde nada, porque el broker conserva la cola de la sesión persistente y los nodos su backlog, y el worker no confirma lo que no guardó.

## Consecuencias

- La evidencia ya no se puede borrar con `TRUNCATE` desde la aplicación ni por el dueño sin desactivar antes el trigger de forma explícita.
- El despliegue necesita un superusuario para la primera instalación y el login `iot_migrator` para las siguientes, y detener el worker durante las migraciones que toquen tablas de evidencia.
- `persisted_at` y `occurred_at` son fiables para medir la latencia recepción → `COMMIT` en el banco de resiliencia (T2.8).
- ADR-004 sigue siendo la referencia del modelo de datos; este ADR documenta las restricciones añadidas por encima.
