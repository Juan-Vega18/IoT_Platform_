"""Valores de ``data`` de un nodo simulado: onda senoidal + ruido gaussiano + nulos.

Función pura y determinista con la semilla, para poder probarla y reproducir una corrida.
"""

from __future__ import annotations

import math
import random
from typing import Any


class DataGenerator:
    def __init__(self, config: dict[str, Any], seed: int) -> None:
        self.fields: list[dict[str, Any]] = list(config["fields"])
        self.constants: dict[str, Any] = dict(config.get("constants") or {})
        self.rng = random.Random(seed)

    def sample(self, t: float) -> dict[str, Any]:
        data: dict[str, Any] = dict(self.constants)
        for f in self.fields:
            if f.get("null_rate", 0) and self.rng.random() < f["null_rate"]:
                data[f["name"]] = None  # sin lectura válida: null, nunca un valor inventado
                continue
            period = float(f.get("period_s", 600))
            value = float(f["base"]) + float(f.get("amplitude", 0)) * math.sin(
                2 * math.pi * t / period
            )
            if f.get("noise_sd", 0):
                value += self.rng.gauss(0, float(f["noise_sd"]))
            data[f["name"]] = round(value, int(f.get("decimals", 3)))
        return data
