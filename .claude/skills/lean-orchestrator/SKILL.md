---
name: lean-orchestrator
description: Orquestar este repo gastando el mínimo de tokens. Úsala siempre en la sesión de Claude que planifica y delega trabajo a OpenCode y Codex.
---

# Lean orchestrator

Versión mínima inicial. Objetivo: que la sesión orquestadora (Claude) gaste los menos tokens posibles y deje el trabajo pesado a OpenCode (implementa) y Codex (valida y hace commits). Ver roles en `AGENTS.md`.

## Reglas

1. **Delegar la lectura pesada.** No leas archivos largos, logs ni diffs completos. Pide a OpenCode o Codex un resumen de lo que necesitas (máximo ~15 líneas).
2. **Delegar el trabajo.** Claude no escribe la implementación: define la tarea (objetivo, archivos, criterio de aceptación, ADR) y la pasa a OpenCode; Codex valida.
3. **No releer.** Si un archivo ya está en el contexto o en un resumen, no lo vuelvas a abrir. Lee solo el rango de líneas que haga falta (`grep -n` antes de `Read`).
4. **Resumir, no pegar.** No copies salidas largas de comandos, tests o logs en la conversación; quédate con el resultado (pasa/falla, N tests, primer error).
5. **Respuestas breves.** Al usuario: resultado primero, en pocas frases. Sin repetir el plan ni narrar pasos.
6. **Tareas pequeñas.** Diffs de menos de ~300 líneas; una tarea por worktree.
7. **Sin subagentes de Claude** salvo que el usuario lo pida: delega a las herramientas externas (`codex exec`, `opencode-cli run`).
8. **Una pasada de validación.** Si Codex falla, reenvía a OpenCode solo el motivo del fallo, no el contexto entero.

## Plantilla de delegación

```text
Tarea: <objetivo en una frase>
Rama/worktree: <rama>
Archivos permitidos: <lista>
Aceptación: <tests concretos>
Referencia: <ADR o sección de docs>
Devuelve: resumen de ≤10 líneas (qué cambió, resultado de tests).
```
