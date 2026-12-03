"""¿Sobrevive una suscripción al reinicio de Mosquitto? (ADR-008)

Un suscriptor MQTT 5 con sesión persistente se suscribe y se desconecta; un
publicador envía "before"; se reinicia el broker; el publicador envía "after";
el suscriptor reconecta. Imprime lo recibido, el reason code de cada PUBACK
(16 = No matching subscribers) y el session_present de cada CONNACK.

    python bench/check_share_restart.py eclipse-mosquitto:2 't/+' 19101 chk1
    python bench/check_share_restart.py eclipse-mosquitto:2 '$share/g/t/+' 19102 chk2
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from paho.mqtt import client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties

CONF = Path(__file__).with_name("check_share_restart.conf")


def sh(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True)


def main(image: str, topic: str, port: int, name: str) -> None:
    sh("docker", "rm", "-f", name)
    sh("docker", "volume", "rm", name)
    sh("docker", "run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:1883",
       "-v", f"{CONF}:/mosquitto/config/mosquitto.conf:ro", "-v", f"{name}:/mosquitto/data",
       image)
    time.sleep(2.5)
    received: list[str] = []
    session_present: list[bool] = []
    puback: list[int] = []

    def client(client_id: str) -> mqtt.Client:
        c = mqtt.Client(CallbackAPIVersion.VERSION2, client_id=client_id, protocol=mqtt.MQTTv5)
        c.on_message = lambda _c, _u, m: received.append(m.payload.decode())
        c.on_connect = lambda _c, _u, f, _rc, _p: session_present.append(f.session_present)
        c.on_publish = lambda _c, _u, _mid, rc, _p: puback.append(rc.value)
        props = Properties(PacketTypes.CONNECT)
        props.SessionExpiryInterval = 3600
        c.connect("127.0.0.1", port, clean_start=False, properties=props)
        c.loop_start()
        time.sleep(0.5)
        return c

    def publish(payload: str) -> None:
        pub = client("P")
        pub.publish("t/a", payload, 1).wait_for_publish()
        time.sleep(1.5)
        pub.disconnect()
        pub.loop_stop()

    try:
        sub = client("W")
        sub.subscribe(topic, 1)
        time.sleep(0.5)
        sub.disconnect()
        sub.loop_stop()
        publish("before")
        sh("docker", "restart", "-t", "10", name)
        time.sleep(2)
        publish("after")
        sub = client("W")
        time.sleep(2)
        sub.loop_stop()
        print(image, topic, "recibidos:", received, "PUBACK:", puback,
              "session_present:", session_present)
    finally:
        sh("docker", "rm", "-f", name)
        sh("docker", "volume", "rm", name)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4])
