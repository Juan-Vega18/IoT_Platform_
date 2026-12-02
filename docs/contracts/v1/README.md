# Contrato del mensaje v1

Artefactos normativos de [ADR-003](../../architecture/decisions/ADR-003-contrato-del-mensaje.md).

| Archivo | Qué valida |
|---|---|
| `envelope.schema.json` | El sobre común (identidad, tiempo, entrega). JSON Schema draft 2020-12. |
| `device-types/<id>.v<version>.schema.json` | Solo el objeto `data` de ese tipo de dispositivo. Una versión publicada no se edita. |
| `examples/valid-*.json` | Deben pasar el sobre y el esquema de su tipo. |
| `examples/invalid-*.json` | Deben fallar; documentan rechazos típicos. |

Reglas que JSON Schema no expresa y aplica el worker (ADR-003 §2 y §3): UTF-8, claves duplicadas, tamaño máximo de 16 KiB, coherencia topic ↔ `node.id` ↔ tenant ↔ registro, y huella JCS (RFC 8785).

Comprobación manual rápida (la fase 2 la convierte en test, tarea T2.3):

```bash
python -m pip install jsonschema
python - <<'PY'
import json, glob
from jsonschema import Draft202012Validator
env = json.load(open("envelope.schema.json"))
for p in sorted(glob.glob("examples/*.json")):
    errs = list(Draft202012Validator(env).iter_errors(json.load(open(p))))
    print(p, "válido" if not errs else errs[0].message)
PY
```
