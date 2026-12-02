"""API de consultas de lectura de la plataforma metrológica (ADR-003, ADR-004, ADR-006).

Todo lo de este paquete es **solo lectura** y está **filtrado por tenant**:

- series de observaciones por nodo (tiempo del dispositivo, del servidor o secuencia),
- agregados por ventana,
- informe de integridad por nodo y arranque,
- acceso al payload crudo con su SHA-256,
- exportación CSV/Parquet con metadatos de trazabilidad.

El router se expone como ``app.queries.router.router`` y se monta con ``prefix="/api/v1"``.
"""
