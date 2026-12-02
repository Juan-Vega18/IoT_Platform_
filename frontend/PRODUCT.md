# Product

<!-- impeccable:product-schema 1 -->

> Escrito el 2026-12-02 a partir del brief de J, `AGENTS.md`, `docs/plataforma-nueva/VISION_Y_REQUISITOS.md` y los ADR-001 a ADR-004. No hubo entrevista: los puntos marcados *(inferido)* esperan confirmación de J.

## Platform

web

## Stack

React 19 + TypeScript + Tailwind CSS 4 (Vite), TanStack Query para la capa de datos, uPlot para series temporales largas. Consume la API real (`backend/openapi.json`); la demo de `infra/demo` la alimenta con nodos simulados. *(delegado: elegido por el hilo del frontend; uPlot porque dibuja cientos de miles de puntos sin interpolar ni bloquear.)*

## Users

- **Investigadora o investigador responsable de una campaña de medición** *(inferido)*: registra nodos, revisa si la campaña está completa y exporta datos para análisis y publicación. Necesita poder defender cada dato: de qué nodo, de qué arranque, en qué secuencia, con qué reloj.
- **Operador de laboratorio** *(inferido)*: vigila que los nodos estén enviando, detecta silencios, huecos y reinicios, y abre el payload crudo cuando algo no cuadra.
- **Lector** (`viewer`): consulta sin modificar.

Roles del ADR-004: `owner`, `operator`, `viewer` por tenant.

## Product Purpose

Plataforma **metrológica y científica** de alta capacidad de lectura y almacenamiento: cualquier microcontrolador publica JSON por MQTT y el servidor preserva cada observación con su identidad `(node_id, boot_counter, sample_sequence)`, la clasifica (NEW, GAP, OUT_OF_ORDER, DUPLICATED, IDENTITY_CONFLICT) y guarda los bytes exactos recibidos. La interfaz web deja ver y demostrar esa integridad, no solo graficar valores.

Éxito: una persona puede responder en segundos "¿falta algo de este nodo?", "¿qué llegó exactamente?" y "¿este archivo exportado es lo que hay en la base?".

## Positioning

Lo que un dashboard IoT genérico no puede decir con verdad: cada punto de la gráfica se puede abrir hasta sus bytes originales y su SHA-256; los huecos se cuentan por secuencia, no se adivinan por tiempo; los tres relojes (dispositivo, recepción, persistencia) se muestran separados; y la exportación trae su propia huella para verificarla.

## Operating Context

- Sesiones largas frente a un monitor de laboratorio o de oficina, y consultas rápidas desde el teléfono en campo *(inferido)*.
- Origen: el servidor E-NOSE Fase II (5 ESP32, paper aceptado en INFONOR 2026). La plataforma nueva lo generaliza a N nodos y N tipos de dispositivo.
- La interfaz habla con `backend/` (FastAPI). La API no se suscribe a MQTT; la ingesta es del `worker/`.

## Capabilities and Constraints

- Login con usuario y tenants con rol.
- Registro de nodos (identificador global que nunca se reutiliza; baja lógica, nunca borrado) y de tipos de dispositivo (versiones inmutables: para cambiar un esquema se publica `version + 1`).
- Series temporales por campo de `data`, con eje de tiempo de servidor o de dispositivo.
- Integridad por arranque: huecos actuales (`missing_sequences`), huecos rellenados, duplicados, fuera de orden, conflictos de identidad, regresiones de arranque, caídas del receptor.
- Visor del payload crudo: bytes exactos, hash verificado en el navegador, metadatos MQTT.
- Exportación CSV/NDJSON con huella SHA-256 verificable.
- **La evidencia es de solo lectura**: la interfaz no ofrece editar ni borrar observaciones, recepciones ni eventos.
- Telegram queda fuera del alcance por ahora (J).
- Pendiente: nombre del producto. Se usa "IoT Platform" (nombre del repositorio) como marca provisional.

## Brand Commitments

- Idioma de la interfaz: **español**.
- J pidió evitar el aspecto genérico generado por IA y apoyarse en Hallmark, Impeccable, Taste Skill, frontend-design de Anthropic y no-ai-design-slop.
- Debe leerse como un **instrumento científico serio**, no como un dashboard genérico.

## Evidence on Hand

- Contrato del mensaje v1 y ejemplos: `docs/contracts/v1/`.
- Esquema de base de datos: `docs/architecture/decisions/ADR-004-esquema-postgresql.md`.
- Paper INFONOR 2026: `docs/paper/`.
- En la demo (`infra/demo`) los nodos son simulados por el banco de resiliencia y la interfaz lo dice en pantalla; el resto del camino (broker, worker, PostgreSQL, API) es el real. No se inventan clientes, métricas ni testimonios.

## Product Principles

1. **Una cifra sin unidad, sin reloj o sin identidad no es un dato.** Todo valor visible dice de dónde viene.
2. **Preservar primero, interpretar después.** Lo que se muestra "bonito" se marca como vista; la evidencia son los bytes.
3. **Lo que falta se ve.** Un hueco, un duplicado o un reinicio nunca se suaviza ni se interpola.
4. **Verificable por quien lo usa.** Hashes calculados en el navegador, no solo afirmados por el servidor.
5. **El instrumento desaparece en la tarea.** Densidad, familiaridad y estados completos antes que ornamento.

## Accessibility & Inclusion

WCAG 2.2 AA: contraste de texto ≥ 4,5:1, foco visible, navegación por teclado, estados que no dependen solo del color (texto + forma), movimiento reducido respetado. Cifras en tipografía monoespaciada legible (Atkinson Hyperlegible Mono, cero con barra).
