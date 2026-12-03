"""Ingesta MQTT con confirmación manual tras el COMMIT (ADR-004 §4)."""

from __future__ import annotations

import logging
import signal
import ssl
from collections.abc import Callable
from datetime import UTC, datetime
from math import ceil, isfinite
from queue import Empty, Queue
from threading import Event, RLock, Thread, current_thread
from types import FrameType
from typing import Literal, cast

from paho.mqtt import client as mqtt
from paho.mqtt.enums import CallbackAPIVersion, MQTTErrorCode
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from worker.config import Settings
from worker.mqtt.types import ConnectionEventSink, MessageHandler, ReceivedMessage

logger = logging.getLogger(__name__)
_SHUTDOWN_TIMEOUT_SECONDS = 5.0
# MQTT 5: otra conexión con el mismo client ID tomó la sesión. Reconectar
# provocaría una guerra de sesiones entre réplicas (ADR-009).
_SESSION_TAKEN_OVER = 142


class _NetworkClient(mqtt.Client):
    """Notifica al worker cómo termina el hilo creado por loop_start()."""

    on_loop_exit: Callable[[MQTTErrorCode | Exception], None]

    def loop_forever(
        self, timeout: float = 1.0, retry_first_connection: bool = False
    ) -> MQTTErrorCode:
        try:
            result = super().loop_forever(timeout, retry_first_connection)
        except Exception as error:
            self.on_loop_exit(error)
            return mqtt.MQTT_ERR_UNKNOWN
        self.on_loop_exit(result)
        return result


class IngestClient:
    """Procesa en FIFO con un único consumidor y una sesión MQTT persistente."""

    def __init__(
        self,
        settings: Settings,
        handler: MessageHandler,
        events: ConnectionEventSink | None = None,
        *,
        on_stopped: Callable[[], None] | None = None,
        backoff_initial: float = 1.0,
        backoff_max: float = 30.0,
        batch_max: int = 1,
    ) -> None:
        if not (0 < backoff_initial <= backoff_max and isfinite(backoff_max)):
            raise ValueError("El backoff debe cumplir 0 < inicial <= máximo < infinito")
        if batch_max < 1:
            raise ValueError("batch_max debe ser al menos 1")
        self._settings = settings
        self._handler = handler
        # Lote = mensajes ya en la cola local; nunca se espera a llenarlo.
        self._batch_max = batch_max if hasattr(handler, "handle_batch") else 1
        # Cada tramo usa el mismo COMMIT y ACK en FIFO. El broker puede reponer
        # crédito mientras se escribe el siguiente, con transacciones independientes.
        if settings.ingest_ack_chunk:
            self._batch_max = min(self._batch_max, settings.ingest_ack_chunk)
        self._events = events
        self._on_stopped = on_stopped
        self._backoff_initial = backoff_initial
        self._backoff_max = backoff_max
        self._queue: Queue[tuple[Event, ReceivedMessage] | Literal["retry"] | None] = Queue()
        self._lock = RLock()
        self._generation: Event | None = None
        self._subscription: tuple[int, ReasonCode, bool] | None = None
        self._pending_messages: list[tuple[Event, ReceivedMessage]] = []
        self._retrying: Literal["subscription", "persistence"] | None = None
        self._network_error: RuntimeError | None = None
        self._stopping = Event()
        self._interrupted = False
        self._processor: Thread | None = None

        mqtt5 = settings.mqtt_protocol == 5
        self._client = _NetworkClient(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=settings.mqtt_connect_client_id,
            protocol=mqtt.MQTTv5 if mqtt5 else mqtt.MQTTv311,
            clean_session=None if mqtt5 else False,
            manual_ack=True,
        )
        if settings.mqtt_tls:
            self._client.tls_set(
                ca_certs=str(settings.mqtt_ca_file) if settings.mqtt_ca_file else None,
                cert_reqs=ssl.CERT_REQUIRED,
            )
        if settings.mqtt_username is not None and settings.mqtt_password is not None:
            self._client.username_pw_set(
                settings.mqtt_username, settings.mqtt_password.get_secret_value()
            )
        self._client.reconnect_delay_set(ceil(backoff_initial), ceil(backoff_max))
        self._client.on_connect = self._on_connect
        self._client.on_subscribe = self._on_subscribe
        self._client.on_disconnect = self._on_disconnect
        self._client.on_socket_close = self._on_socket_close
        self._client.on_message = self._on_message
        self._client.on_loop_exit = self._on_loop_exit

    def _start_network(self) -> None:
        settings = self._settings
        # connect_async usa las mismas opciones de CONNECT sin bloquear start().
        if settings.mqtt_protocol == 5:
            properties = cast(Callable[[int], Properties], Properties)(PacketTypes.CONNECT)
            properties.SessionExpiryInterval = settings.mqtt_session_expiry_seconds
            self._client.connect_async(
                settings.mqtt_host, settings.mqtt_port, clean_start=False, properties=properties
            )
        else:
            self._client.connect_async(settings.mqtt_host, settings.mqtt_port)
        result = self._client.loop_start()
        if result != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"No se pudo iniciar el bucle MQTT ({result})")

    def start(self) -> None:
        """Inicia el bucle MQTT y el procesador en segundo plano."""
        with self._lock:
            if self._processor is not None:
                return
            self._queue = Queue()
            self._network_error = None
            self._stopping.clear()
            self._retrying = None
            self._processor = Thread(target=self._process, name="mqtt-ingest", daemon=True)
            self._processor.start()
            try:
                self._start_network()
            except Exception as error:
                self._fail_network(type(error).__name__)
                raise

    def stop(self, timeout: float = 10.0) -> None:
        """Desconecta y espera hasta timeout por el procesador en curso."""
        with self._lock:
            processor = self._processor
            if processor is None:
                return
            if not self._stopping.is_set():
                self._stopping.set()
                self._invalidate_generation()
                self._queue.put_nowait(None)
                self._client.disconnect()
        if processor is not current_thread():
            processor.join(timeout)

    def run_forever(self) -> None:
        """Ejecuta hasta una señal, stop() o un fallo del bucle MQTT."""
        def interrupt(_signum: int, _frame: FrameType | None) -> None:
            # No toma candados, ni siquiera el que usa Event.set().
            self._interrupted = True

        previous_int = signal.signal(signal.SIGINT, interrupt)
        previous_term = signal.signal(signal.SIGTERM, interrupt)
        try:
            self.start()
            while not self._interrupted and not self._stopping.wait(0.25):
                pass
        finally:
            # El procesador se encarga del cierre. El hilo principal solo espera
            # hasta el plazo, aunque la ingesta o un callback sigan bloqueados.
            processor = self._processor
            if processor is not None:
                generation = self._generation
                self._queue.put_nowait(None)
                processor.join(_SHUTDOWN_TIMEOUT_SECONDS)
                if processor.is_alive() and generation is not None:
                    # Invalida el ACK pendiente sin esperar al candado de los callbacks.
                    generation.set()
            signal.signal(signal.SIGINT, previous_int)
            signal.signal(signal.SIGTERM, previous_term)
            if self._processor is None:
                self._interrupted = False
        if self._network_error is not None:
            raise self._network_error

    def abort(self, reason: str) -> None:
        """Detiene la ingesta desde otro hilo; run_forever() termina con error."""
        self._fail_network(reason)

    def _on_loop_exit(self, result: MQTTErrorCode | Exception) -> None:
        with self._lock:
            if self._interrupted:
                return
            if isinstance(result, Exception):
                self._fail_network(type(result).__name__)
            elif not self._stopping.is_set() and self._retrying is None:
                self._fail_network(str(result))

    def _fail_network(self, reason: str) -> None:
        with self._lock:
            if self._network_error is None:
                self._network_error = RuntimeError(f"Falló el bucle MQTT ({reason})")
                logger.error("%s", self._network_error)
            if not self._stopping.is_set():
                self._stopping.set()
                self._invalidate_generation()
                self._queue.put_nowait(None)

    def _on_connect(
        self,
        client: mqtt.Client,
        _userdata: object,
        flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        with self._lock:
            if self._interrupted or self._stopping.is_set():
                client.disconnect()
                return
            if reason_code.is_failure:
                logger.error("El broker rechazó la conexión MQTT (%s)", reason_code)
                return
            self._generation = Event()
            result, mid = client.subscribe(
                [
                    (self._settings.telemetry_subscription, 1),
                    (self._settings.status_subscription, 1),
                ],
            )
            if result != mqtt.MQTT_ERR_SUCCESS or mid is None:
                self._reject_subscriptions("SUBSCRIBE_FAILED", {"result": int(result)})
                return
            self._subscription = mid, reason_code, flags.session_present

    def _on_subscribe(
        self,
        _client: mqtt.Client,
        _userdata: object,
        mid: int,
        reason_codes: list[ReasonCode],
        _properties: Properties | None,
    ) -> None:
        with self._lock:
            if self._subscription is None or mid != self._subscription[0]:
                return
            if len(reason_codes) != 2 or any(code != 1 for code in reason_codes):
                self._reject_subscriptions(
                    "SUBACK_QOS_1_REQUIRED", {"reason_codes": [code.value for code in reason_codes]}
                )
                return
            _, reason_code, session_present = self._subscription
            self._subscription = None
            for entry in self._pending_messages:
                self._queue.put_nowait(entry)
            self._pending_messages.clear()
        self._connection_event(
            "WORKER_CONNECTED", str(reason_code), {"session_present": session_present}
        )

    def _reject_subscriptions(self, reason: str, details: dict[str, object]) -> None:
        logger.error("Fallaron las suscripciones MQTT con QoS 1 (%s, %s)", reason, details)
        self._connection_event("WORKER_DISCONNECTED", reason, details)
        self._disconnect_for_retry("subscription")
        self._queue.put_nowait("retry")

    def _on_disconnect(
        self,
        _client: mqtt.Client,
        _userdata: object,
        flags: mqtt.DisconnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        with self._lock:
            self._invalidate_generation()
            if self._retrying == "subscription":
                return
        self._connection_event(
            "WORKER_DISCONNECTED",
            str(reason_code),
            {"from_server": flags.is_disconnect_packet_from_server},
        )
        if flags.is_disconnect_packet_from_server and reason_code.value == _SESSION_TAKEN_OVER:
            self._fail_network("SESSION_TAKEN_OVER")

    def _on_socket_close(self, _client: mqtt.Client, _userdata: object, _socket: object) -> None:
        # Paho puede cerrar el socket sin on_disconnect antes de una reconexión.
        # Invalidar aquí impide que un ACK tardío entre en la cola del socket nuevo.
        with self._lock:
            self._invalidate_generation()

    def _connection_event(
        self,
        event_type: Literal["WORKER_CONNECTED", "WORKER_DISCONNECTED"],
        reason_code: str,
        details: dict[str, object],
    ) -> None:
        if self._events is not None:
            try:
                self._events.connection_event(event_type, reason_code, details)
            except Exception as error:
                logger.warning("No se pudo registrar %s (%s)", event_type, type(error).__name__)

    def _on_message(
        self, _client: mqtt.Client, _userdata: object, message: mqtt.MQTTMessage
    ) -> None:
        received_at = datetime.now(UTC)
        with self._lock:
            if self._generation is not None and not self._interrupted:
                received = ReceivedMessage(
                    topic=message.topic,
                    payload=bytes(message.payload),
                    qos=message.qos,
                    retain=message.retain,
                    dup=message.dup,
                    mid=message.mid,
                    server_received_at=received_at,
                    receiver_id=self._settings.mqtt_client_id,
                    broker_id=self._settings.broker_id,
                )
                entry = self._generation, received
                if self._subscription is not None:
                    # Una sesión reanudada puede entregar PUBLISH antes del SUBACK.
                    self._pending_messages.append(entry)
                else:
                    self._queue.put_nowait(entry)

    def _invalidate_generation(self) -> None:
        # Se llama con el candado tomado, sin que on_message pueda encolar.
        if self._generation is not None:
            self._generation = None
            self._subscription = None
            self._pending_messages.clear()
            while True:
                try:
                    self._queue.get_nowait()
                except Empty:
                    break

    def _process(self) -> None:
        delay = self._backoff_initial
        pending: tuple[Event, ReceivedMessage] | Literal["retry"] | None = None
        has_pending = False
        try:
            while not self._interrupted and not self._stopping.is_set():
                if has_pending:
                    entry, has_pending = pending, False
                else:
                    entry = self._queue.get()
                if entry is None or self._interrupted:
                    break
                if entry == "retry":
                    self._restart_network(delay)
                    delay = min(delay * 2, self._backoff_max)
                    continue
                generation, message = entry
                batch = [message]
                while len(batch) < self._batch_max:
                    try:
                        following = self._queue.get_nowait()
                    except Empty:
                        break
                    if following is None or following == "retry":
                        pending, has_pending = following, True
                        break
                    if following[0] is not generation:
                        # De otra conexión: el siguiente lote lo descarta o procesa.
                        pending, has_pending = following, True
                        break
                    batch.append(following[1])
                with self._lock:
                    if self._interrupted or self._stopping.is_set():
                        break
                    if generation is not self._generation:
                        continue
                if self._persist_and_ack(generation, batch):
                    # Un CONNACK por sí solo no demuestra que la BD se recuperó.
                    delay = self._backoff_initial
                elif self._recover(generation):
                    self._restart_network(delay)
                    delay = min(delay * 2, self._backoff_max)
        except Exception as error:
            self._fail_network(type(error).__name__)
        finally:
            try:
                try:
                    self.stop(timeout=0)
                    self._stop_network()
                finally:
                    if self._on_stopped is not None:
                        self._on_stopped()
            except Exception as error:
                self._fail_network(type(error).__name__)
            with self._lock:
                self._stopping.set()
                self._interrupted = False
                self._processor = None

    def _persist_and_ack(self, generation: Event, messages: list[ReceivedMessage]) -> bool:
        if self._interrupted or self._stopping.is_set():
            return True
        try:
            if len(messages) == 1:
                self._handler.handle(messages[0])
            else:
                self._handler.handle_batch(messages)  # type: ignore[attr-defined]
        except Exception as error:
            logger.error(
                "No se pudo guardar el mensaje MQTT mid=%d (lote de %d) (%s)",
                messages[0].mid, len(messages), type(error).__name__,
            )
            return False

        # ACK tras el COMMIT y en el orden de llegada.
        for message in messages:
            try:
                with self._lock:
                    if generation is not self._generation or generation.is_set():
                        return True
                    if message.qos == 0:
                        continue
                    result = self._client.ack(message.mid, message.qos)
            except OSError as error:
                logger.error(
                    "No se pudo confirmar MQTT mid=%d (%s)", message.mid, type(error).__name__
                )
                return False
            if result != mqtt.MQTT_ERR_SUCCESS:
                logger.error("No se pudo confirmar MQTT mid=%d (%s)", message.mid, result)
                return False
        return True

    def _recover(self, generation: Event) -> bool:
        with self._lock:
            if self._interrupted or generation is not self._generation:
                return False
            self._disconnect_for_retry("persistence")
        return True

    def _disconnect_for_retry(self, reason: Literal["subscription", "persistence"]) -> None:
        self._retrying = reason
        self._invalidate_generation()
        self._client.disconnect()

    def _restart_network(self, delay: float) -> None:
        self._stop_network()
        if not self._interrupted and not self._stopping.wait(delay):
            with self._lock:
                if not self._interrupted and not self._stopping.is_set():
                    self._retrying = None
                    self._start_network()

    def _stop_network(self) -> None:
        # disconnect() termina el bucle de Paho. Esperar evita que compita con
        # el siguiente CONNECT. El cierre adicional cubre un CONNECT en curso.
        self._client.loop_stop()
        with self._lock:
            if self._client.socket() is not None:
                self._client.disconnect()
            # Paho 2.x conserva el par de sockets de aviso tras loop_stop().
            self._client._reset_sockets()
