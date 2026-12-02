# ADR-001: Arquitectura de ingesta

- **Estado:** aceptada (la elección concreta del broker sigue abierta)
- **Fecha:** 2026-12-02
- **Decide:** J

## Contexto

El servidor E-NOSE se suscribía con QoS 0 y sesión limpia, y su callback `on_message` retornaba antes de persistir. Con el backend caído, el broker ya había dado PUBACK a los nodos y nadie guardaba los datos (339 muestras perdidas con el backend detenido 5 min, paper INFONOR 2026 §3.1 y §6). La plataforma nueva debe aceptar N nodos de cualquier microcontrolador y escalar la ingesta.

## Decisión

1. **Broker MQTT propio**: EMQX o Mosquitto, en lugar de HiveMQ Cloud.
2. **Worker de ingesta separado** de la API, en Python, con:
   - **QoS 1** y **sesión persistente** con **client ID estable** por réplica;
   - **suscripción compartida** (`$share/<grupo>/<topic>`) para repartir carga entre réplicas;
   - **ACK manual después del `COMMIT`** en PostgreSQL.
3. **PostgreSQL** como fuente de verdad, con **TimescaleDB opcional** para series de tiempo.
4. **API FastAPI** separada (login, nodos, consulta), que no se suscribe a MQTT.

## Consecuencias

- Un fallo del worker antes del `COMMIT` provoca reentrega: la idempotencia por `(node_id, boot_counter, sample_sequence)` es obligatoria.
- El broker debe persistir sesiones y colas en disco y tener cupo suficiente para el tiempo que el worker pueda estar caído.
- Se puede escalar el worker a varias réplicas sin consumo duplicado.

## Pendiente

- Elegir entre **EMQX** (dashboard, ACL y autenticación por API, sesiones durables) y **Mosquitto** (más ligero y simple). `infra/docker-compose.yml` trae ambos como perfiles para probarlos.
- Confirmación de aplicación al nodo (además del PUBACK).
