# Design

Sistema visual de la interfaz. Partió del tema **Console** de Hallmark (repartido 1/3 para este brief) y se aplica en modo *app screen*: la herramienta desaparece en la tarea.

## Idea

Un instrumento llevado por gente cuidadosa. Fondo grafito en tres luminosidades, paneles de línea fina cortados de una superficie, y dos significados de color que no se intercambian:

- **Azul frío = lo que escribió un instrumento**: lecturas, trazas, marcas de tiempo, lo recibido.
- **Ámbar = una persona o una desviación**: la acción principal, la selección actual, quién hizo un cambio, un aviso.
- Verde y rojo solo para estado: completo, falta, conflicto.

Variante **papel** (`data-theme="paper"`, o la preferencia clara del sistema) para luz de día e impresión, con los mismos significados.

## Tipos

- **Host Grotesk** 400/500 para todo lo que lee una persona: títulos, etiquetas, botones. Etiquetas en minúscula de frase, nunca versalitas espaciadas.
- **Atkinson Hyperlegible Mono** solo para lo que midió o escribió el sistema: identidades, valores con unidad, UTC, hashes, bytes. Cero con barra y cifras tabulares.

## Firma

La **cinta de secuencias**: cada arranque dibujado de la secuencia 0 a la última, con el eje en secuencia y no en tiempo. Lo que falta hoy se corta en rojo; lo que faltó y llegó después queda como hueco con borde azul.

## Reglas

- Toda cifra va con su unidad, su reloj o su identidad.
- Cuatro estados en cada región con datos: cargando (esqueleto), vacío (qué va aquí y cómo llenarlo), error (qué falló y qué hacer) y lleno.
- Estado de la vista en la URL (`vista`, `campo`, `rango`, `reloj`, `obs`, filtros).
- Movimiento solo para estado, 120 a 220 ms; nada se anima al cargar.
- Controles de 36 px (44 px en táctil), radio 6 px; paneles de radio 10 px, sin sombra.
- Por debajo de 60rem la barra superior pasa a menú; por debajo de 48rem las tablas pasan a filas apiladas.

Tokens: `src/styles/tokens.css`. Comprobado con `sloplint` de Hallmark (0 FAIL; desvíos de la escala de 4 px en controles, documentados en la cabecera de `app.css`) e `impeccable detect` (sin hallazgos).
