# Imagen única de la demo con el worker, la API y el simulador del banco de resiliencia.
# Contexto de construcción: la raíz del repositorio (ver docker-compose.demo.yml).
FROM python:3.12-slim

WORKDIR /app
COPY worker/ ./worker/
COPY backend/ ./backend/
COPY simulator/ ./simulator/
COPY docs/contracts/ ./docs/contracts/
COPY infra/demo/preparar.sh infra/demo/sembrar.py ./demo/
RUN pip install --no-cache-dir ./worker ./backend ./simulator \
    && useradd --system --no-create-home iot \
    && mkdir -p /var/lib/iot-demo /var/lib/iot-simulator \
    && chown iot /var/lib/iot-demo /var/lib/iot-simulator

USER iot
