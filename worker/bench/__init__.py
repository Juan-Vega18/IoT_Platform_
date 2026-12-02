"""Banco de resiliencia v1 del worker (T2.8).

Simula N nodos que cumplen el contrato v1 (ADR-003), provoca fallos en el
broker, el worker, PostgreSQL y los propios nodos, y compara lo que los nodos
tomaron con lo que quedó en PostgreSQL. El informe JSON es la función de
aptitud de las variantes del ciclo evolutivo (docs/plan/FASE-2-TAREAS.md).
"""
