"""Análisis libre sobre la evidencia: explorador de consultas, Y frente a X, marcas de
integridad para gráficas y flujo en vivo (SSE).

Todo es de solo lectura y reutiliza las garantías de ``app.queries``: transacción
``READ ONLY`` con ``statement_timeout``, filtro por tenant con 404 y cada punto con su
identidad ``(node_id, boot_counter, sample_sequence)``. Ver ``README.md``.
"""
