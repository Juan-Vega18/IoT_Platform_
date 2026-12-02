// Configuración NO secreta del nodo de referencia. Cada valor se puede
// sobrescribir con -D en platformio.ini o en secrets.h (que se incluye antes).
#pragma once

#if __has_include("secrets.h")
#include "secrets.h"
#elif defined(IOT_CI_BUILD)
// Solo para compilar en CI: valores de ejemplo, nunca para flashear un nodo.
#include "secrets.example.h"
#else
#error "Falta include/secrets.h: copia include/secrets.example.h a include/secrets.h y rellénalo (está en .gitignore)."
#endif

#ifndef IOT_FIRMWARE_VERSION
#define IOT_FIRMWARE_VERSION "ref-node-0.1.0"
#endif

// Tipo de dispositivo registrado en la plataforma (docs/contracts/v1/device-types/).
#ifndef IOT_DEVICE_TYPE_ID
#define IOT_DEVICE_TYPE_ID "generic-env"
#endif
#ifndef IOT_DEVICE_TYPE_VERSION
#define IOT_DEVICE_TYPE_VERSION 1
#endif

// Muestreo.
#ifndef IOT_SAMPLE_PERIOD_MS
#define IOT_SAMPLE_PERIOD_MS 5000
#endif

// Reloj (ADR-003 §3): NTP mientras la última sincronización tenga menos de
// IOT_CLOCK_FRESH_WINDOW_MS; después, ESTIMATED con incertidumbre creciente.
#ifndef IOT_NTP_SERVER_1
#define IOT_NTP_SERVER_1 "pool.ntp.org"
#endif
#ifndef IOT_NTP_SERVER_2
#define IOT_NTP_SERVER_2 "time.google.com"
#endif
#ifndef IOT_CLOCK_FRESH_WINDOW_MS
#define IOT_CLOCK_FRESH_WINDOW_MS 3600000ULL
#endif
#ifndef IOT_CLOCK_BASE_UNCERTAINTY_MS
#define IOT_CLOCK_BASE_UNCERTAINTY_MS 50.0
#endif
#ifndef IOT_CLOCK_DRIFT_PPM
#define IOT_CLOCK_DRIFT_PPM 100.0
#endif

// Backlog en RAM (ranuras x bytes). ESP8266 tiene ~40 KB de heap libre.
// El arranque comprueba que el peor caso de cuerpo cabe en la ranura.
#if defined(ESP8266)
#ifndef IOT_BODY_SLOT_BYTES
#define IOT_BODY_SLOT_BYTES 640
#endif
#ifndef IOT_BACKLOG_SLOTS
#define IOT_BACKLOG_SLOTS 24
#endif
#else
#ifndef IOT_BODY_SLOT_BYTES
#define IOT_BODY_SLOT_BYTES 896
#endif
#ifndef IOT_BACKLOG_SLOTS
#define IOT_BACKLOG_SLOTS 64  // ≈ 56 KB de .bss; 128 desborda la DRAM estática (80 es el máximo medido)
#endif
#endif
#ifndef IOT_DRAIN_PER_LOOP
#define IOT_DRAIN_PER_LOOP 20
#endif

// MQTT 3.1.1, clean_session=false (ADR-002: alternativa a MQTT 5).
#ifndef IOT_MQTT_KEEPALIVE_S
#define IOT_MQTT_KEEPALIVE_S 30
#endif
#ifndef IOT_MQTT_TIMEOUT_MS
#define IOT_MQTT_TIMEOUT_MS 5000
#endif
#ifndef IOT_MQTT_BUFFER_BYTES
#define IOT_MQTT_BUFFER_BYTES 1280
#endif
#ifndef IOT_STATUS_PERIOD_MS
#define IOT_STATUS_PERIOD_MS 60000
#endif
