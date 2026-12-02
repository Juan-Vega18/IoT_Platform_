#!/bin/sh
# Restaura la copia de seguridad de E-NOSE en un PostgreSQL 18 temporal (Docker) y exporta
# todas las recepciones, seudonimizadas, a un JSONL.gz listo para cargar en la demo.
#
#   sh importadores/enose/restaurar_y_exportar.sh /ruta/E_NOSE_BACKUPS/enose-20261001T195026Z.dump /ruta/salida
#
# - Solo LEE la copia (montada en modo lectura); comprueba antes su SHA-256 contra el
#   .manifest.json que la acompaña.
# - El volcado es de pg_dump 18 (formato 1.16): un pg_restore 16 no lo lee, por eso el
#   contenedor usa postgres:18.
# - Necesita Docker y el entorno del worker (cd worker && uv venv && uv pip install -e .).
# - Al terminar borra el contenedor temporal.
set -eu

DUMP=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
SALIDA=${2:-$(pwd)}
AQUI=$(cd "$(dirname "$0")" && pwd)
PY=${PYTHON:-$AQUI/../../worker/.venv/bin/python}
NOMBRE=enose-restauracion-$$
PUERTO=${ENOSE_PG_PUERTO:-55432}

MANIFIESTO="${DUMP%.dump}.manifest.json"
if [ -f "$MANIFIESTO" ]; then
  esperado=$("$PY" -c "import json,sys; print(json.load(open(sys.argv[1]))['sha256'])" "$MANIFIESTO")
  real=$("$PY" -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$DUMP")
  [ "$esperado" = "$real" ] || { echo "SHA-256 del volcado no coincide con el manifiesto" >&2; exit 1; }
  echo "== Volcado íntegro ($real)"
fi

trap 'docker rm -f "$NOMBRE" >/dev/null 2>&1 || true' EXIT
docker run -d --name "$NOMBRE" -e POSTGRES_PASSWORD=solo-local -e POSTGRES_DB=enose \
  -p "127.0.0.1:$PUERTO:5432" -v "$DUMP:/copia.dump:ro" postgres:18 >/dev/null
for _ in $(seq 1 60); do
  docker exec "$NOMBRE" pg_isready -U postgres -d enose >/dev/null 2>&1 && break
  sleep 1
done
sleep 2
echo "== Restaurando"
docker exec "$NOMBRE" psql -q -U postgres -c "CREATE ROLE enose" >/dev/null
docker exec "$NOMBRE" pg_restore -U postgres -d enose --no-owner /copia.dump
docker exec "$NOMBRE" psql -U postgres -d enose -c \
  "SELECT 'measurements' t, count(*) FROM measurements UNION ALL SELECT 'message_instances', count(*) FROM message_instances"

mkdir -p "$SALIDA"
echo "== Exportando"
"$PY" "$AQUI/exportar_legado.py" --dsn "postgresql://postgres:solo-local@127.0.0.1:$PUERTO/enose" \
  --salida "$SALIDA/enose-completo.jsonl.gz" --manifiesto "$SALIDA/enose-completo.manifiesto.json"
echo "== Listo: $SALIDA/enose-completo.jsonl.gz"
