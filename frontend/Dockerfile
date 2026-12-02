# Interfaz compilada servida por nginx. Contexto de construcción: la raíz del repositorio,
# porque la interfaz importa ejemplos de docs/contracts/v1. La API va detrás del mismo origen
# en /api/ (ver infra/demo/nginx.conf), así que no hace falta CORS.
FROM node:22-alpine AS build
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY docs/contracts/ /src/docs/contracts/
COPY frontend/ ./
ARG VITE_API_BASE_URL=/api/v1
ARG VITE_DEMO_NOTICE=
ARG VITE_DEMO_LOGIN=
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL VITE_DEMO_NOTICE=$VITE_DEMO_NOTICE VITE_DEMO_LOGIN=$VITE_DEMO_LOGIN
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /src/frontend/dist /usr/share/nginx/html
