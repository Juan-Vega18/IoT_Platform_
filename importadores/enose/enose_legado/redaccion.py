"""Seudonimización de los datos personales que viajaban en el payload de E-NOSE.

El firmware E-NOSE enviaba en ``connectivity.wifi`` el nombre de la red (SSID), el BSSID
del punto de acceso, la MAC y la IP local del nodo. Son datos personales o de la red de
quien hizo el experimento y no pueden publicarse en el repositorio.

No se borran: se sustituyen por un seudónimo estable (``redactado-wifi-1``,
``redactado-ap-1``, ``redactado-mac-1``, ``redactado-ip-1``…) asignado por orden de primera
aparición. Así se sigue pudiendo responder
"¿cambió de red o de punto de acceso entre dos observaciones?" sin revelar cuál era.
La tabla de equivalencias nunca se escribe en disco.
"""

from __future__ import annotations

import copy
from typing import Any

# (ruta dentro del payload, prefijo del seudónimo)
CAMPOS_SENSIBLES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("connectivity", "wifi", "ssid"), "wifi"),
    (("connectivity", "wifi", "bssid"), "ap"),
    (("connectivity", "wifi", "mac"), "mac"),
    (("connectivity", "wifi", "ip"), "ip"),
)


class Seudonimizador:
    """Asigna seudónimos estables por campo dentro de una misma exportación."""

    def __init__(self) -> None:
        self._tablas: dict[str, dict[str, str]] = {}

    def _seudonimo(self, prefijo: str, valor: str) -> str:
        tabla = self._tablas.setdefault(prefijo, {})
        if valor not in tabla:
            tabla[valor] = f"redactado-{prefijo}-{len(tabla) + 1}"
        return tabla[valor]

    def aplicar(self, payload: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        """Devuelve una copia seudonimizada y las rutas que se cambiaron."""
        salida = copy.deepcopy(payload)
        rutas: list[str] = []
        for ruta, prefijo in CAMPOS_SENSIBLES:
            padre: Any = salida
            for clave in ruta[:-1]:
                padre = padre.get(clave) if isinstance(padre, dict) else None
            if not isinstance(padre, dict) or ruta[-1] not in padre:
                continue
            valor = padre[ruta[-1]]
            if isinstance(valor, str) and valor != "":
                padre[ruta[-1]] = self._seudonimo(prefijo, valor)
                rutas.append(".".join(ruta))
        return salida, rutas


def contiene_dato_sensible(payload: Any) -> bool:
    """True si algún campo sensible conserva un valor que no es seudónimo."""
    for ruta, prefijo in CAMPOS_SENSIBLES:
        nodo: Any = payload
        for clave in ruta:
            nodo = nodo.get(clave) if isinstance(nodo, dict) else None
        if isinstance(nodo, str) and nodo != "" and not nodo.startswith(f"redactado-{prefijo}-"):
            return True
    return False
