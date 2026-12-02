# Plataforma IoT genérica: visión y requisitos iniciales

> Borrador de partida. Recoge lo acordado hasta el 2026-12-02. Las decisiones marcadas **ABIERTA** deben cerrarse como ADR antes de implementarlas.

## 1. Objetivo
Generalizar el servidor E-NOSE en una plataforma donde **cualquier microcontrolador** publique JSON por MQTT y el servidor lo preserve con la misma integridad por observación demostrada en el paper, para **N nodos** y varios usuarios.

## 2. Requisitos acordados
| # | Requisito | Origen |
|---|---|---|
| R1 | Cualquier MCU (ESP32, RP2040, STM32…) publica **JSON** por **MQTT sobre TLS** | Generalización del contrato del paper (§2.2: "el punto de integración es el mensaje JSON, no el hardware") |
| R2 | **QoS 1 con sesión persistente** también en la **suscripción** del servidor (clean session = false, client ID estable) | Cierra la brecha PUBACK ≠ persistencia (paper §3.1 y §6; deuda crítica 1) |
| R3 | Backend **FastAPI + PostgreSQL** | Decisiones aceptadas en E-NOSE |
| R4 | **Login de usuario** | Deuda abierta §30.19 de E-NOSE |
| R5 | **N nodos** registrables, sin topics ni esquemas fijos por proyecto | Generalización |
| R6 | Identidad por observación `(node_id, boot_counter, sample_sequence)`, deduplicación y clasificación NEW/DUPLICATED/GAP/OUT_OF_ORDER | Núcleo validado en el paper |
| R7 | Preservar el payload original; no hacer procesamiento científico en la ingesta | Principio *Preserve first. Process later.* |

## 3. Forma propuesta del mensaje genérico (ABIERTA)
```json
{
  "schema_version": "1",
  "node":     { "id": "dev-001", "boot_counter": 12, "firmware": "x.y.z" },
  "time":     { "timestamp_utc": "2026-12-02T18:00:00Z", "ntp_synced": true },
  "sampling": { "sample_sequence": 4812 },
  "delivery": { "type": "LIVE" },
  "data":     { "...": "campos libres del dispositivo" }
}
```
Solo la identidad, el tiempo y la entrega son obligatorios. `data` se guarda íntegro en JSONB.

## 4. Decisiones abiertas a resolver como ADR
1. Broker: mantener HiveMQ Cloud (cupo de 10 GB/mes y límites de sesión persistente/cola) o usar uno propio (Mosquitto/EMQX).
2. ACK de aplicación al nodo (confirmación de persistencia) además del PUBACK.
3. Convención de topics multiusuario, por ejemplo `{tenant}/{node_id}/telemetry`, y ACL por dispositivo.
4. Modelo de usuarios, roles y propiedad de los nodos; método de autenticación (sesión, JWT).
5. Guardar el payload una sola vez (evitar duplicarlo en `message_instances`).
6. Registro y aprovisionamiento de nodos (credenciales MQTT por dispositivo).
7. Contratos formales de REST y WebSocket.
8. Hosting (seguir en Azure Container Apps o mover a otro servicio).

## 5. Flujo de desarrollo multiagente
| Rol | Agente | Responsabilidad |
|---|---|---|
| Orquestador | Claude | Plan, descomposición en tareas, ADRs, revisión de coherencia con este documento |
| Implementador | OpenCode | Escribe el código de cada tarea |
| Validador | Codex | Ejecuta tests y revisa; hace los **commits en Git** |

Reglas heredadas de E-NOSE (AGENTS §37): leer AGENTS.md primero, cambios pequeños y testeables, no tocar el contrato sin instrucción explícita, sin secretos en Git, y detenerse ante un conflicto en lugar de saltarse la arquitectura.

## 6. Qué se reutiliza
Ver la tabla completa en [`../legacy-enose/RESUMEN_PROYECTO_PREVIO.md`](../legacy-enose/RESUMEN_PROYECTO_PREVIO.md) §8.
