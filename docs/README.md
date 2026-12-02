# Documentación: IoT server platform

Índice de la documentación del proyecto. La plataforma nueva parte del servidor **E-NOSE Fase II** (5 ESP32, MQTT → FastAPI → PostgreSQL, desplegado en Azure) y de su artículo en INFONOR 2026.

## Estructura

```text
docs/
├── README.md                              ← este índice
├── paper/
│   ├── INFONOR2026_Vega_Contreras_Salas.pdf   artículo final (26 pp.)
│   └── README.md                              ficha y cifras clave
├── legacy-enose/
│   ├── AGENTS_E-NOSE_original.md              bitácora técnica original de E-NOSE (sin modificar)
│   ├── ANALISIS_CODIGO_E-NOSE.md              contraste con el código real: BD, topics, JSON, ingesta, qué reutilizar
│   └── RESUMEN_PROYECTO_PREVIO.md             resumen en español: arquitectura, decisiones, resultados, deudas, reutilización
├── plataforma-nueva/
│   └── VISION_Y_REQUISITOS.md                 requisitos de la plataforma genérica, decisiones abiertas y flujo multiagente
└── architecture/decisions/
    └── ADR-001-arquitectura-de-ingesta.md     broker propio + worker con suscripción compartida y ACK tras COMMIT
```

## Por dónde empezar
1. **Qué se hizo y por qué:** [`legacy-enose/RESUMEN_PROYECTO_PREVIO.md`](legacy-enose/RESUMEN_PROYECTO_PREVIO.md)
1b. **Cómo está hecho de verdad el código:** [`legacy-enose/ANALISIS_CODIGO_E-NOSE.md`](legacy-enose/ANALISIS_CODIGO_E-NOSE.md)
2. **Qué demostró el paper:** [`paper/README.md`](paper/README.md)
3. **Hacia dónde vamos:** [`plataforma-nueva/VISION_Y_REQUISITOS.md`](plataforma-nueva/VISION_Y_REQUISITOS.md)
4. **Detalle completo de E-NOSE:** [`legacy-enose/AGENTS_E-NOSE_original.md`](legacy-enose/AGENTS_E-NOSE_original.md), para consulta (5 400 líneas)

## Notas
- `AGENTS_E-NOSE_original.md` es un documento histórico y no se edita. El AGENTS.md de la plataforma nueva será otro archivo.
- El código de E-NOSE no forma parte de este repositorio. El resumen marca con **[verificar en código]** lo que falta contrastar.
- Las decisiones nuevas se registran como ADR en `docs/architecture/decisions/ADR-NNN-titulo.md`, la misma convención de E-NOSE.

*Última actualización: 2026-12-02.*
