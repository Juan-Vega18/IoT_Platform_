# ADR-008: Alta robusta de nodos, ficha versionada y nodos simulados

- **Estado:** propuesta
- **Fecha:** 2026-12-02
- **Decide:** J
- **Complementa:** [ADR-003](ADR-003-contrato-del-mensaje.md) (sin cambiar el contrato), [ADR-004](ADR-004-esquema-postgresql.md) (sin tocar las tablas de evidencia)

## Contexto

La plataforma debe servir a **cualquier** usuario con un microcontrolador que hable MQTT. El alta actual pedía solo `node_id`, alias, tipo y primer arranque, y entregaba la credencial. J pidió un alta más robusta: imagen del dispositivo, versión del microcontrolador, firmware, sensores, red (Wi-Fi estable o no), energía, etc., para **conectarlos después con lógica**; además, código listo para la placa, un validador del contrato y nodos simulados sin hardware.

## Decisión

1. **Ficha técnica versionada** (`node_profiles`, migración `api_0003_alta_nodos`): JSON validado por la API (`NodeProfileIn`, `profile_schema: 1`) con plataforma, placa, MCU y revisión, firmware esperado, sensores (modelo, campo de `data`, unidad), ubicación, conectividad y calidad de red esperada, alimentación, periodo y fuente de reloj esperados. **Solo inserción**: cada cambio es `version + 1` (trigger), con huella SHA-256 JCS, autor, nota y un evento `NODE_PROFILE_VERSIONED` con los campos que cambiaron. Concurrencia optimista (`expected_version`). Nunca guarda secretos (sin contraseñas de Wi-Fi ni MQTT; los campos desconocidos se rechazan).
2. **Fotos** (`node_photos`): JPEG/PNG/WebP de hasta 2 MiB, firma del formato comprobada, SHA-256, solo inserción. La ficha apunta a una foto **del mismo nodo** (FK compuesta).
3. **Alta en una transacción** (`POST /tenants/{t}/nodes/onboard`): nodo + foto + ficha v1 + credencial MQTT. Si algo falla, no queda nada a medias. La contraseña se entrega una vez (como antes).
4. **Kit de conexión** (`GET /nodes/{id}/onboarding-kit`): topic, JSON de ejemplo generado desde el esquema del tipo, reglas del contrato y código para ESP32/ESP8266 (`secrets.h` del firmware de referencia), MicroPython y Python (Raspberry Pi/Linux). Nunca incluye la contraseña: lleva un marcador que la interfaz sustituye en el navegador justo tras el alta.
5. **Validador** (`POST /nodes/{id}/contract-check`): ejecuta el **mismo** `worker.contract.validator.validate` con un registro de solo lectura, explica el rechazo y cómo arreglarlo, predice la clasificación (`NEW`, `GAP`, `OUT_OF_ORDER`, `DUPLICATED`, `IDENTITY_CONFLICT`, con la misma consulta que el worker) y compara con la ficha (periodo, reloj, firmware, campos). No guarda nada.
6. **Nodos simulados** (`simulated_nodes` + servicio nuevo `simulator/`): la API guarda la configuración deseada (auditada, con `config_revision`); el servicio, con su propio rol `iot_simulator` (solo puede escribir `reported_*`), la ejecuta con una subclase de `worker/bench/simulator.py` **sin modificarlo** y publica al broker real. La API sigue sin hablar MQTT (AGENTS.md §7.6). Un nodo simulado es un nodo normal (`hardware.platform = 'simulated'`), no recibe credencial propia, no pasa a físico ni al revés, y la interfaz lo marca siempre. Límite: 10 en marcha por tenant (cola de HiveMQ gratis, ADR-007).

## Consecuencias

- La identidad `(node_id, boot_counter, sample_sequence)`, el contrato v1 y las tablas de evidencia no cambian.
- La API necesita el paquete del worker instalado para el validador (sin él responde 503); la demo ya instala ambos.
- La ficha queda lista para reglas futuras (p. ej. tolerancia de silencio mayor con red "con cortes", alerta si `period_ms` o `time.source` no coinciden con lo esperado).
- `api_0003` se encadena tras `api_0002_graficas_tableros` (hilo de gráficas): hay que fusionar ese PR primero.
