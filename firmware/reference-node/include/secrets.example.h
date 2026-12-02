// PLANTILLA. Copia este archivo a include/secrets.h (ignorado por git) y
// rellena los valores de TU nodo. Nunca subas secrets.h al repositorio.
#pragma once

// --- Wi-Fi ---
#define IOT_WIFI_SSID "mi-red"
#define IOT_WIFI_PASSWORD "cambiar"

// --- Broker MQTT (ADR-002: agnóstico; HiveMQ Cloud hoy, Mosquitto después) ---
#define IOT_MQTT_HOST "broker.example.org"
#define IOT_MQTT_PORT 8883
#define IOT_MQTT_TLS 1  // 0 solo con IOT_ALLOW_INSECURE_MQTT (broker local de pruebas)
#define IOT_MQTT_USERNAME "lab-a-node-001"
#define IOT_MQTT_PASSWORD "cambiar"

// CA que firma el certificado del broker (PEM). Con TLS se verifica siempre.
// HiveMQ Cloud usa Let's Encrypt: ISRG Root X1.
#define IOT_MQTT_CA_CERT \
  "-----BEGIN CERTIFICATE-----\n" \
  "...pega aquí la CA...\n" \
  "-----END CERTIFICATE-----\n"

// --- Identidad asignada por la plataforma al dar de alta el nodo (ADR-003 §2, §5) ---
#define IOT_TENANT_ID "lab-a"
#define IOT_NODE_ID "lab-a-node-001"
// boot_counter inicial si la NVS está vacía. En la re-alta de un nodo cuya NVS
// se borró, la plataforma entrega un valor > último boot_counter conocido.
#define IOT_INITIAL_BOOT_COUNTER 0ULL
