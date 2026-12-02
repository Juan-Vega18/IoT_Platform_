# Resultados del banco de rendimiento de la API de consultas

Fecha: 2026-12-02. Máquina: contenedor en la nube, 4 vCPU, 15 GB de RAM, disco local.
PostgreSQL 16 (`shared_buffers=1GB`, `work_mem=64MB`). La API corre en proceso (ASGI, sin red)
con el rol `iot_api`, una transacción `REPEATABLE READ, READ ONLY` por petición y el usuario
de un tenant (8 de los 24 nodos son visibles para él).

Datos generados con `seed_bench.py`: 24 nodos (uno de 3 M observaciones y 23 de 500 000) con
5 arranques cada uno, ~0,1 % de huecos, ~0,1 % fuera de orden, ~1 % de duplicados,
~0,01 % de conflictos de identidad, ~0,1 % de rechazos y un 5 % de observaciones sin reloj.
Las consultas apuntan al nodo de 3 M salvo que se diga otra cosa. Cada cifra es la mediana
(p50) y el p95 de 5 repeticiones tras una de calentamiento.

## Conclusiones

1. **Sin la migración 0003 los listados de observaciones no funcionan**: el recuento de
   recepciones por observación recorre `raw_messages` entera (la FK `observation_id` no tenía
   índice) y las cinco variantes agotan el `statement_timeout` de 30 s. Con 0003 bajan a
   8–40 ms (1.ª página de 100: 8 ms; páginas de 1000 en mitad del rango: 35–40 ms).
2. El detalle de una observación con sus recepciones pasa de 4,5 s a 6 ms (mismo índice).
3. Recepciones filtradas por clasificación: el índice parcial necesita el predicado
   `classification IN (...)`; con `IS DISTINCT FROM 'NEW'` el planificador no lo usaba
   (1,4 s → 5 ms tras el cambio).
4. Recepciones de todo un tenant: filtrar por tenant sobre la tabla completa costaba 19 s.
   Se reescribió como una consulta acotada por índice por nodo (`LATERAL`) más los rechazos
   sin nodo registrado: 18 ms.
5. La compilación JIT de PostgreSQL añadía 300–450 ms a las consultas grandes sin
   compensar; se desactiva en la sesión de consultas (`SET LOCAL jit = off`).
6. Lo que queda por encima de 1 s escanea de verdad cientos de miles de filas y extrae un
   campo de `jsonb`: serie de una semana (605 000 filas → 4 000 puntos, 1,6 s), agregados
   horarios de una semana (1,2 s), informe de integridad de un nodo de 3 M observaciones
   (2,1 s; 0,3 s con 500 000). Las exportaciones van a ~30 000 filas/s en CSV (240 MB por
   semana en 21 s) y Parquet comprime 4× respecto a CSV. Si hiciera falta más, el siguiente
   paso son agregados continuos (TimescaleDB, ADR-004 §7) o una proyección por ventana, que
   requieren ADR propio.
7. `CREATE INDEX CONCURRENTLY` de los 8 índices sobre la BD de 21 GB tardó 79 s sin bloquear
   escrituras. Ocupan ~1,8 GB (los dos de observaciones, ~1,3 GB).

## Antes: esquema 0002 (sin los índices de 0003)

Una sola repetición por consulta (las que fallan tardan 30 s). La fila «integridad: nodo de
500 k obs» dio 404 porque en esa pasada apuntaba a un nodo de otro tenant (corregido después).


Datos: 14,485,387 observaciones, 14,644,346 recepciones, 16,063 eventos; BD 21 GB.

| Consulta | HTTP | p50 ms | p95 ms | máx ms | bytes |
|---|---|---:|---:|---:|---:|
| observaciones: 1.ª página (server, desc, 100) | 500 | 30051.8 | 30051.8 | 30051.8 | 21 |
| observaciones: página en mitad del rango (asc, 1000) | 500 | 30006.8 | 30006.8 | 30006.8 | 21 |
| observaciones: eje device, 1 día, 1000 | 500 | 30006.8 | 30006.8 | 30006.8 | 21 |
| observaciones: eje sequence, boot 3, 1000 | 500 | 30006.4 | 30006.4 | 30006.4 | 21 |
| observaciones: sin data, 1000 | 500 | 30005.9 | 30005.9 | 30005.9 | 21 |
| series: 1 día (86 400 → 4 000 pts) | 200 | 325.5 | 325.5 | 325.5 | 159,745 |
| series: 1 semana (604 800 → 4 000 pts) | 200 | 1773.7 | 1773.7 | 1773.7 | 135,670 |
| agregados: 1 h × 1 semana | 200 | 1219.0 | 1219.0 | 1219.0 | 51,251 |
| agregados: 1 min × 1 día | 200 | 251.4 | 251.4 | 251.4 | 498,502 |
| integridad: nodo de 3 M obs (5 arranques) | 200 | 5923.1 | 5923.1 | 5923.1 | 49,625 |
| integridad: nodo de 500 k obs | 404 | 2.4 | 2.4 | 2.4 | 31 |
| huecos: 1.ª página | 200 | 205.4 | 205.4 | 205.4 | 9,967 |
| recepciones: IDENTITY_CONFLICT del nodo | 200 | 486.8 | 486.8 | 486.8 | 59,405 |
| recepciones: DUPLICATED del nodo, 1000 | 200 | 63.7 | 63.7 | 63.7 | 586,149 |
| recepciones: tenant completo, 1.ª página | 200 | 19136.5 | 19136.5 | 19136.5 | 57,946 |
| recepciones: rechazos del tenant | 200 | 31.8 | 31.8 | 31.8 | 60,058 |
| crudo: detalle + SHA-256 recalculado | 200 | 3.7 | 3.7 | 3.7 | 2,244 |
| crudo: bytes exactos | 200 | 2.9 | 2.9 | 2.9 | 502 |
| auditoría: tenant completo | 200 | 6.2 | 6.2 | 6.2 | 32,145 |
| auditoría: CRITICAL del nodo | 200 | 4.8 | 4.8 | 4.8 | 29,613 |
| observación: detalle con recepciones | 200 | 4489.4 | 4489.4 | 4489.4 | 1,398 |
| exportar CSV: 1 día (86 400 filas) | 200 | 3633.6 | 3633.6 | 3633.6 | 40,452,083 |
| exportar Parquet: 1 día | 200 | 2310.6 | 2310.6 | 2310.6 | 10,174,775 |
| exportar CSV: 1 semana (604 800 filas) | 200 | 21041.2 | 21041.2 | 21041.2 | 240,393,214 |

## Después: con 0003 y los ajustes de consulta


Datos: 14,485,387 observaciones, 14,644,346 recepciones, 16,063 eventos; BD 23 GB.

| Consulta | HTTP | p50 ms | p95 ms | máx ms | bytes |
|---|---|---:|---:|---:|---:|
| observaciones: 1.ª página (server, desc, 100) | 200 | 7.8 | 8.1 | 8.1 | 75,506 |
| observaciones: página en mitad del rango (asc, 1000) | 200 | 31.3 | 40.2 | 40.2 | 749,440 |
| observaciones: eje device, 1 día, 1000 | 200 | 31.7 | 97.3 | 97.3 | 753,472 |
| observaciones: eje sequence, boot 3, 1000 | 200 | 33.1 | 33.5 | 33.5 | 751,291 |
| observaciones: sin data, 1000 | 200 | 27.2 | 28.1 | 28.1 | 682,630 |
| series: 1 día (86 400 → 4 000 pts) | 200 | 274.7 | 304.8 | 304.8 | 168,489 |
| series: 1 semana (604 800 → 4 000 pts) | 200 | 1615.8 | 1635.1 | 1635.1 | 198,717 |
| agregados: 1 h × 1 semana | 200 | 1185.8 | 1234.4 | 1234.4 | 51,251 |
| agregados: 1 min × 1 día | 200 | 210.6 | 218.3 | 218.3 | 498,490 |
| integridad: nodo de 3 M obs (5 arranques) | 200 | 2112.5 | 2319.1 | 2319.1 | 49,625 |
| integridad: nodo de 500 k obs | 200 | 328.2 | 433.3 | 433.3 | 47,681 |
| huecos: 1.ª página | 200 | 197.8 | 207.4 | 207.4 | 9,967 |
| recepciones: IDENTITY_CONFLICT del nodo | 200 | 4.6 | 4.7 | 4.7 | 59,405 |
| recepciones: DUPLICATED del nodo, 1000 | 200 | 15.7 | 15.9 | 15.9 | 586,149 |
| recepciones: tenant completo, 1.ª página | 200 | 16.2 | 19.4 | 19.4 | 57,946 |
| recepciones: rechazos del tenant | 200 | 17.2 | 21.2 | 21.2 | 60,058 |
| crudo: detalle + SHA-256 recalculado | 200 | 3.6 | 3.9 | 3.9 | 2,244 |
| crudo: bytes exactos | 200 | 3.2 | 3.7 | 3.7 | 502 |
| auditoría: tenant completo | 200 | 5.9 | 6.5 | 6.5 | 32,145 |
| auditoría: CRITICAL del nodo | 200 | 4.0 | 4.0 | 4.0 | 29,613 |
| observación: detalle con recepciones | 200 | 4.2 | 4.3 | 4.3 | 1,398 |
| exportar CSV: 1 día (86 400 filas) | 200 | 3318.0 | 3784.1 | 3784.1 | 40,452,083 |
| exportar Parquet: 1 día | 200 | 2327.2 | 2530.9 | 2530.9 | 10,174,775 |
| exportar CSV: 1 semana (604 800 filas) | 200 | 20458.6 | 21467.6 | 21467.6 | 240,393,214 |

Concurrencia 16: 170.6 peticiones/s (p50 90.8 ms, p95 111.3 ms) sobre la 1.ª página de observaciones de 8 nodos.
