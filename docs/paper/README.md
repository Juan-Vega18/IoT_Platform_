# Paper INFONOR 2026

**Archivo:** `INFONOR2026_Vega_Contreras_Salas.pdf` (26 páginas, versión final)

**Título:** Arquitectura IoT de bajo costo con integridad y trazabilidad de datos para campañas científicas longitudinales
*(A Low-Cost IoT Architecture for Data Integrity and Traceability in Longitudinal Scientific Campaigns)*

**Autores:** Juan David Vega Jurado, Astrid Liliana Contreras, Carlos Arturo Salas, Universidad Autónoma de Bucaramanga.

**Estado:** aceptado en INFONOR 2026; versión final entregada para el 2026-10-19.

## En una frase
Cada observación tiene identidad propia (nodo, contador de arranque, secuencia) que se conserva a través del buffer local RAM/LittleFS, MQTT QoS 1 y la persistencia transaccional en PostgreSQL. Así, ninguna pérdida, duplicado o reordenamiento pasa en silencio.

## Cifras clave
- 0 faltantes por identidad en la línea base de 5 nodos (12 125/12 125) y en los cortes de Wi-Fi multinodo (1 967/1 967).
- Autonomía local de unos 32 min (384 muestras) antes de `STORAGE_FULL` controlado.
- Duplicados de QoS 1 entre 5 % y 33 %, siempre absorbidos por la deduplicación.
- Pérdidas medidas: 10 muestras en RAM por corte de energía y 339 con el backend detenido 5 min.

## Limitación principal que motiva la plataforma nueva
El PUBACK del broker no equivale a persistencia. Con el backend caído, los nodos liberan datos que nadie guarda. Para cerrar esa brecha hace falta una suscripción QoS 1 con sesión persistente y un client ID estable (Secciones 3.1 y 6 del paper).

Resumen completo con tablas: [`../legacy-enose/RESUMEN_PROYECTO_PREVIO.md`](../legacy-enose/RESUMEN_PROYECTO_PREVIO.md) §6.
