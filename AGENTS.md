# AGENTS.md: reglas para agentes

Este archivo es la primera lectura obligatoria para cualquier agente (Claude, OpenCode, Codex u otro) que trabaje en este repositorio. Si una instrucción de tarea contradice este archivo o un ADR aceptado, **detente y pregunta** en lugar de saltarte la arquitectura.

Idioma del proyecto: **español** (documentación, commits, PRs y comentarios de código). Los identificadores de código pueden ir en inglés.

## 1. Roles

| Rol | Agente | Hace | No hace |
|---|---|---|---|
| Orquestador | **Claude** | Planifica, divide el trabajo en tareas pequeñas, escribe y mantiene ADRs y documentación, revisa la coherencia con la arquitectura, abre los PRs | No escribe la lógica de producción salvo correcciones menores |
| Implementador | **OpenCode** | Escribe el código y los tests de cada tarea dentro de su worktree | No hace commits en ramas compartidas, no cambia contratos ni ADRs por su cuenta |
| Validador | **Codex** | Ejecuta tests, lint y tipos; revisa el diff contra la tarea y los ADRs; **hace los commits** y empuja la rama | No reescribe la solución: si falla, devuelve la tarea a OpenCode con el motivo |

Ciclo de cada tarea:

```text
Claude define la tarea  →  OpenCode implementa  →  Codex valida
        ▲                                             │
        └──────────── falla: vuelve con motivo ◀──────┤
                                                      ▼
                                   pasa: Codex hace commit y push → Claude abre/actualiza el PR
```

Cuando se usen varias variantes de una misma tarea (ciclo de evaluación tipo programación genética), cada variante va en su propio worktree y Codex las puntúa con los mismos tests; solo la ganadora llega a commit.

## 2. Definición de una tarea

Claude entrega cada tarea con:

- **Dificultad y modelo** (ver §2.1).
- **Objetivo** en una frase.
- **Archivos** que puede tocar (y cuáles no).
- **Criterio de aceptación**: tests concretos que deben pasar.
- **ADR o sección** de la documentación que aplica.

Una tarea debe caber en un diff pequeño y revisable (orientativo: menos de ~300 líneas cambiadas).

### 2.1 Modelo según la dificultad

Los modelos de OpenCode y Codex **no son fijos**: Claude elige el modelo **por tarea**, según su dificultad, y lo indica en la definición de la tarea.

| Dificultad | Ejemplos | Modelo |
|---|---|---|
| Baja | docs, renombrados, tests sencillos, configuración | modelo gratis o barato (p. ej. `opencode/big-pickle`) |
| Media | un endpoint, una consulta, un módulo acotado | modelo intermedio |
| Alta | ingesta con ACK manual, concurrencia, idempotencia, esquema de BD, seguridad | el modelo más potente disponible |

- Se empieza por el modelo más barato que razonablemente pueda resolver la tarea; si falla la validación dos veces por falta de capacidad (no por un error de enunciado), se sube un nivel.
- La validación de Codex en tareas de dificultad alta usa un modelo al menos igual de potente que el de la implementación.
- El modelo usado se anota en el PR, para ajustar la tabla con la experiencia.
- Los nombres concretos de modelos cambian con el tiempo; esta tabla define el criterio, no una lista cerrada.

## 3. Ramas

- `main`: siempre estable. **Nadie empuja directo a `main`**; todo entra por PR.
- Ramas de trabajo, con prefijo según el tipo:
  - `feat/<area>-<descripcion>` (nueva funcionalidad, p. ej. `feat/worker-ack-manual`)
  - `fix/<area>-<descripcion>`
  - `docs/<descripcion>`
  - `infra/<descripcion>`
  - `chore/<descripcion>`
- `<area>` es una de: `backend`, `worker`, `infra`, `docs`, `firmware`.
- Variantes de una misma tarea: `feat/<area>-<descripcion>--v1`, `--v2`, etc. Solo la ganadora se fusiona; las demás se borran.
- Ramas creadas por sesiones de Claude en la nube pueden usar el prefijo `claude/`.

## 4. Worktrees

Cada agente que implementa trabaja en su propio worktree para no pisar a otros:

```bash
# desde la raíz del repo principal
git fetch origin
git worktree add ../iot_platform-wt/<rama> -b <rama> origin/main
# ... trabajo ...
git worktree remove ../iot_platform-wt/<rama>     # al terminar y fusionar
git worktree prune
```

Reglas:

- Los worktrees viven **fuera** del repo, en `../iot_platform-wt/`.
- Un worktree = una rama = una tarea (o una variante).
- No compartas un worktree entre dos agentes al mismo tiempo.
- Antes de pedir validación, rebasa sobre `origin/main` si `main` avanzó.

## 5. Commits (los hace Codex)

- Formato: `<tipo>(<area>): <resumen en imperativo>`; ejemplo: `feat(worker): confirmar el mensaje MQTT tras el COMMIT`.
- Tipos: `feat`, `fix`, `docs`, `test`, `refactor`, `infra`, `chore`.
- Un commit por cambio lógico; los tests van en el mismo commit que el código que prueban.
- Solo se hace commit si los tests de la tarea pasan.

## 6. Pull requests

- Título con el mismo formato que los commits.
- Descripción: qué cambia, por qué (enlace al ADR o tarea), cómo se probó.
- Un PR no se fusiona sin tests en verde y sin revisión de J.

## 7. Reglas de arquitectura (no negociables sin un ADR nuevo)

1. **QoS 1 de extremo a extremo** y **sesión persistente** en la suscripción del servidor (clean session = false / `clean_start=false` con expiración de sesión), con **client ID estable**.
2. **ACK manual después del `COMMIT`**. El worker nunca confirma al broker un mensaje que no está guardado. Prohibido el auto-ACK.
3. **Suscripción compartida** (`$share/<grupo>/<topic>`) para escalar el worker a varias réplicas sin duplicar consumo.
4. **Idempotencia**: la identidad `(node_id, boot_counter, sample_sequence)` es única; un reenvío se registra como duplicado, no como dato nuevo.
5. **Preservar primero, procesar después**: el payload original se guarda íntegro; nada de procesamiento científico en la ingesta. Un JSON inválido no se descarta en silencio.
6. **La API (`backend/`) no se suscribe a MQTT.** La ingesta es solo del `worker/`.
7. El contrato del mensaje y el esquema de la base de datos no se cambian sin instrucción explícita y ADR.

Las decisiones se registran en `docs/architecture/decisions/ADR-NNN-titulo.md`.

## 8. Seguridad

- **Nunca** subas secretos: contraseñas, tokens (incluido el del bot de Telegram), cadenas de conexión reales, certificados o claves privadas.
- Los secretos van en `.env` (ignorado por Git) o en el gestor de secretos del entorno. `.env.example` solo lleva marcadores.
- **No copies logs** de experimentos (por ejemplo `E_NOSE_EXPERIMENT_HARNESS/results/`) al repositorio: pueden contener tokens.
- No registres en logs URLs ni cabeceras que contengan credenciales.

## 9. Herramientas locales

- Codex: `codex exec -m <modelo> -s workspace-write -C <worktree> "<prompt>"` (fuera de un repo git, añadir `--skip-git-repo-check`).
- OpenCode: `opencode-cli run -m <proveedor/modelo> --auto "<prompt>"` dentro del worktree.
- `<modelo>` se elige por tarea según §2.1.
- Las rutas completas de los binarios dependen de la máquina; no se documentan rutas personales aquí.

## 10. Documentación de referencia

- [`docs/README.md`](docs/README.md): índice.
- [`docs/plataforma-nueva/VISION_Y_REQUISITOS.md`](docs/plataforma-nueva/VISION_Y_REQUISITOS.md): requisitos.
- [`docs/legacy-enose/ANALISIS_CODIGO_E-NOSE.md`](docs/legacy-enose/ANALISIS_CODIGO_E-NOSE.md): qué reutilizar y qué rediseñar del servidor anterior.
- `docs/legacy-enose/AGENTS_E-NOSE_original.md` es histórico: se consulta, no se edita.
