"""Tipos del cliente MQTT de ingesta.

El contrato entre el cliente y el manejador de persistencia es deliberadamente
mínimo: el cliente solo confirma al broker después de que ``handle`` devuelva,
es decir, después de que el mensaje esté guardado (COMMIT incluido).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol


@dataclass(frozen=True, slots=True)
class ReceivedMessage:
    """Mensaje MQTT recibido, tal como llegó, con el instante del callback."""

    topic: str
    payload: bytes
    qos: int
    retain: bool
    dup: bool
    mid: int
    #: Instante en que el callback ``on_message`` recibió el mensaje (UTC).
    server_received_at: datetime
    #: ``mqtt_client_id`` de esta réplica del worker (raw_messages.receiver_id).
    receiver_id: str
    #: Identificador del broker de origen (raw_messages.broker_id).
    broker_id: str


class MessageHandler(Protocol):
    """Manejador de persistencia de un mensaje."""

    def handle(self, msg: ReceivedMessage) -> None:
        """Guarda el mensaje y hace COMMIT.

        Devuelve solo si el mensaje quedó guardado (incluido un rechazo
        guardado). Lanza una excepción si no se pudo guardar; en ese caso el
        cliente no confirma el mensaje al broker.
        """
        ...


class ConnectionEventSink(Protocol):
    """Sumidero best-effort de eventos de conexión del worker."""

    def connection_event(
        self,
        event_type: Literal[
            "WORKER_CONNECTED", "WORKER_DISCONNECTED", "WORKER_STANDBY", "WORKER_LEADER"
        ],
        reason_code: str,
        details: dict[str, Any],
    ) -> None:
        """Registra un evento de conexión.

        Si lanza, el cliente lo anota en el log y continúa: un fallo al
        auditar la conexión no puede detener la ingesta.
        """
        ...
