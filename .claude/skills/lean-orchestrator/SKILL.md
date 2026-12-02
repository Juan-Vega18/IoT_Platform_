---
name: lean-orchestrator
description: Orquestar este repo gastando el mínimo de tokens. Úsala siempre en la sesión de Claude que planifica y delega trabajo a OpenCode y Codex.
---

# Lean orchestrator

Versión propia del proyecto (no hay una skill pública con este nombre para ahorrar tokens; ver «Fuentes consultadas»). Objetivo: que la sesión orquestadora (Claude) gaste los menos tokens posibles y deje el trabajo pesado a OpenCode (implementa) y Codex (valida y hace commits). Ver roles en `AGENTS.md`.

## Reglas

1. **Delegar la lectura pesada.** No leas archivos largos, logs ni diffs completos. Pide a OpenCode o Codex un resumen de lo que necesitas (máximo ~15 líneas).
2. **Delegar el trabajo.** Claude no escribe la implementación: define la tarea (objetivo, archivos, criterio de aceptación, ADR) y la pasa a OpenCode; Codex valida.
3. **No releer.** Si un archivo ya está en el contexto o en un resumen, no lo vuelvas a abrir. Lee solo el rango de líneas que haga falta (`grep -n` antes de `Read`).
4. **Resumir, no pegar.** No copies salidas largas de comandos, tests o logs en la conversación; quédate con el resultado (pasa/falla, N tests, primer error).
5. **Respuestas breves.** Al usuario: resultado primero, en pocas frases. Sin repetir el plan ni narrar pasos.
6. **Tareas pequeñas.** Diffs de menos de ~300 líneas; una tarea por worktree.
7. **Sin subagentes de Claude** salvo que el usuario lo pida: delega a las herramientas externas (`codex exec`, `opencode-cli run`).
8. **Intercambiar archivos, no texto pegado.** Escribe la tarea en un archivo (`.claude/briefs/<rama>.md`, fuera de Git) y pasa solo la ruta a OpenCode o Codex. Pídeles el detalle en un archivo de informe y en la respuesta solo lo necesario para decidir.
9. **Leer secciones, no archivos.** Localiza con `grep` encabezados o símbolos y lee solo ese rango.
10. **Modelo por tarea.** Elige el modelo de OpenCode y Codex según la dificultad (tabla en `AGENTS.md` §2.1): gratis o barato para lo simple, el más potente solo para lo difícil. Sube de nivel solo tras dos fallos por capacidad.
11. **Una pasada de validación.** Si Codex falla, reenvía a OpenCode solo el motivo del fallo, no el contexto entero.

## Plantilla de delegación

```text
Tarea: <objetivo en una frase>
Rama/worktree: <rama>
Dificultad/modelo: <baja|media|alta> / <modelo OpenCode>, <modelo Codex>
Archivos permitidos: <lista>
Aceptación: <tests concretos>
Referencia: <ADR o sección de docs>
Devuelve: resumen de ≤10 líneas (qué cambió, resultado de tests).
```

## Fuentes consultadas

- `scottnarmstrong/LeanAutoformalizationSkills` (licencia CC BY 4.0) tiene una skill `lean-orchestrator`, revisada el 2026-12-02. Está dedicada a formalizar matemáticas en el demostrador Lean 4 (congelar enunciados, auditorías de pruebas, `sorry`), no a ahorrar tokens, así que no se reutiliza su texto. La palabra «lean» aquí significa «ligero».
- Las reglas 8 y 9 se inspiran en las ideas de `context-lean-orchestrator` (`valyastriz/BCDefectsAndEnhancements`). No se pudo verificar su licencia, así que no se copia su texto; las reglas están redactadas aquí.
