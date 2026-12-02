// Nodo de referencia del contrato v1 (ADR-003) para ESP32 y ESP8266.
//
// Garantías que implementa (las comprueba la plataforma, ADR-004):
//   1. boot_counter se incrementa y se PERSISTE (con verificación) antes de
//      la primera publicación. Si no se puede persistir, el nodo no publica.
//   2. sample_sequence empieza en 0 en cada arranque y sube 1 por muestra
//      TOMADA (también si el sensor falla: se envía con null + sensor_status).
//   3. time.source declara la calidad real del reloj (NTP / ESTIMATED / NONE);
//      el instante y el uptime son los de la toma, no los del envío.
//   4. Cada observación se serializa una vez y se reenvía con los mismos bytes;
//      solo cambia `delivery`. Sale del backlog únicamente tras PUBACK (QoS 1).
//   5. Sesión MQTT persistente (clean_session=false, client id = node_id).
#include <Arduino.h>
#include <MQTT.h>
#include <math.h>
#include <sys/time.h>
#include <time.h>

#if defined(ESP32)
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <esp_sntp.h>
#include <esp_system.h>
#include <esp_timer.h>
#elif defined(ESP8266)
#include <ESP8266WiFi.h>
#include <WiFiClientSecure.h>
#include <coredecls.h>
#endif

#include "backlog.h"
#include "boot_store.h"
#include "config.h"
#include "contract_v1.h"
#include "identity_time.h"

#if !IOT_MQTT_TLS && !defined(IOT_ALLOW_INSECURE_MQTT)
#error "MQTT sin TLS solo se permite con -D IOT_ALLOW_INSECURE_MQTT (broker local de pruebas)."
#endif

using namespace iot;

// ---------------------------------------------------------------- estado

static NodeIdentity g_id{};
static char g_reset_reason[32];
static char g_topic_telemetry[128];
static char g_topic_status[128];
static char g_lwt[256];

static Backlog<IOT_BACKLOG_SLOTS, IOT_BODY_SLOT_BYTES> g_backlog;
static char g_msg[IOT_BODY_SLOT_BYTES + 64];

static uint64_t g_next_sequence = 0;     // sample_sequence de la próxima toma
static uint64_t g_next_sample_due = 0;   // uptime_ms
static uint64_t g_next_status_due = 0;
static uint64_t g_next_connect_try = 0;

static ClockState g_clock;
static const ClockConfig kClockCfg{IOT_CLOCK_FRESH_WINDOW_MS,
                                   IOT_CLOCK_BASE_UNCERTAINTY_MS,
                                   IOT_CLOCK_DRIFT_PPM};
static volatile bool g_sync_event = false;

#if IOT_MQTT_TLS
static WiFiClientSecure g_net;
#if defined(ESP8266)
static BearSSL::X509List g_ca(IOT_MQTT_CA_CERT);
#endif
#else
static WiFiClient g_net;
#endif
static MQTTClient g_mqtt(IOT_MQTT_BUFFER_BYTES);

// ---------------------------------------------------------------- utilidades

static uint64_t uptimeMs() {
#if defined(ESP32)
  return (uint64_t)esp_timer_get_time() / 1000ULL;  // 64 bits, sin desborde
#else
  return micros64() / 1000ULL;
#endif
}

static int64_t nowUtcMs() {
  struct timeval tv;
  gettimeofday(&tv, nullptr);
  return (int64_t)tv.tv_sec * 1000LL + tv.tv_usec / 1000;
}

static void fatal(const char* why) {
  // Sin identidad fiable no se publica nada: mejor ningún dato que uno ambiguo.
  for (;;) {
    Serial.printf("[FATAL] %s\n", why);
    delay(10000);
  }
}

static void captureResetReason() {
#if defined(ESP32)
  const char* r = "UNKNOWN";
  switch (esp_reset_reason()) {
    case ESP_RST_POWERON: r = "POWERON"; break;
    case ESP_RST_EXT: r = "EXTERNAL"; break;
    case ESP_RST_SW: r = "SOFTWARE"; break;
    case ESP_RST_PANIC: r = "PANIC"; break;
    case ESP_RST_INT_WDT: r = "INT_WDT"; break;
    case ESP_RST_TASK_WDT: r = "TASK_WDT"; break;
    case ESP_RST_WDT: r = "WDT"; break;
    case ESP_RST_DEEPSLEEP: r = "DEEPSLEEP"; break;
    case ESP_RST_BROWNOUT: r = "BROWNOUT"; break;
    case ESP_RST_SDIO: r = "SDIO"; break;
    default: break;
  }
  strncpy(g_reset_reason, r, sizeof g_reset_reason - 1);
#else
  strncpy(g_reset_reason, ESP.getResetReason().c_str(), sizeof g_reset_reason - 1);
#endif
}

// ---------------------------------------------------------------- sensor
//
// Punto de extensión: sustituir por la lectura real del sensor. El nodo de
// referencia NO inventa valores: sin sensor publica null + NOT_PRESENT.
struct Reading {
  double temperature_c = NAN;
  double relative_humidity_pct = NAN;
  double pressure_pa = NAN;
  SensorStatus status = SensorStatus::NOT_PRESENT;
};

static Reading readSensor() { return Reading{}; }

// ---------------------------------------------------------------- identidad

static void initBootCounter() {
  uint64_t stored = 0;
  bool has = bootstore::read(&stored);
  uint64_t next = 0;
  if (!nextBootCounter(has, stored, IOT_INITIAL_BOOT_COUNTER, &next)) {
    fatal("boot_counter agotado (2^53-1)");
  }
  // Reintenta hasta que la escritura quede verificada. No se publica antes.
  while (!bootstore::writeVerified(next)) {
    Serial.println("[ERROR] no se pudo persistir boot_counter; reintento en 5 s");
    delay(5000);
  }
  g_id.boot_counter = next;
  char buf[24];
  formatU64(next, buf, sizeof buf);
  Serial.printf("[boot] boot_counter=%s (origen: %s)\n", buf,
                has ? "NVS + 1" : "valor provisionado");
}

// ---------------------------------------------------------------- tiempo

static void onTimeSync() { g_sync_event = true; }

#if defined(ESP32)
static void sntpCallback(struct timeval*) { onTimeSync(); }
#endif

static void initClock() {
#if defined(ESP32)
  sntp_set_time_sync_notification_cb(sntpCallback);
#else
  settimeofday_cb([](bool from_sntp) { if (from_sntp) onTimeSync(); });
#endif
  configTime(0, 0, IOT_NTP_SERVER_1, IOT_NTP_SERVER_2);
}

static void handleClockSync() {
  if (!g_sync_event) return;
  g_sync_event = false;
  int64_t utc = nowUtcMs();
  if (utc < kMinPlausibleUtcMs) return;  // sincronización absurda: se ignora
  g_clock.synced = true;
  g_clock.sync_source = TimeSource::NTP;
  g_clock.last_sync_utc_ms = utc;
  g_clock.last_sync_uptime_ms = uptimeMs();
}

// ---------------------------------------------------------------- muestreo

static void takeSample() {
  // El instante se fija ANTES de leer el sensor: es el de la toma.
  const uint64_t up = uptimeMs();
  const SampleTime t = sampleTime(g_clock, kClockCfg, up, nowUtcMs());
  const Reading r = readSensor();

  SampleMeta meta{g_next_sequence++, IOT_SAMPLE_PERIOD_MS};

  char data[160];
  char body[IOT_BODY_SLOT_BYTES];
  size_t dlen = buildGenericEnvData(data, sizeof data, r.temperature_c,
                                    r.relative_humidity_pct, r.pressure_pa, r.status);
  size_t blen = dlen ? buildTelemetryBody(body, sizeof body, g_id, meta, t, data) : 0;
  if (blen == 0 || !g_backlog.push(body, blen)) {
    // Fallo de configuración (tamaño de ranura): el hueco lo verá el servidor como GAP.
    char buf[24];
    formatU64(meta.sample_sequence, buf, sizeof buf);
    Serial.printf("[ERROR] no se pudo serializar sample_sequence=%s\n", buf);
  }
}

// ---------------------------------------------------------------- MQTT

static bool publishStatus(bool online) {
  char data[160];
  char body[320];
  snprintf(data, sizeof data,
           "{\"online\":%s,\"backlog\":%u,\"backlog_capacity\":%u,\"dropped\":%lu,\"rssi_dbm\":%d}",
           online ? "true" : "false", (unsigned)g_backlog.size(),
           (unsigned)g_backlog.capacity(), (unsigned long)g_backlog.dropped(),
           (int)WiFi.RSSI());
  size_t blen = buildStatusBody(body, sizeof body, g_id, data);
  size_t mlen = blen ? finishWithDelivery(g_msg, sizeof g_msg, body, blen, DeliveryType::LIVE, 1) : 0;
  return mlen && g_mqtt.publish(g_topic_status, g_msg, (int)mlen, true, 1);
}

static void ensureConnected() {
  if (g_mqtt.connected() || WiFi.status() != WL_CONNECTED) return;
  uint64_t now = uptimeMs();
  if (now < g_next_connect_try) return;
  g_next_connect_try = now + 5000;

#if IOT_MQTT_TLS && defined(ESP8266)
  // BearSSL necesita la hora para validar el certificado.
  if (!g_clock.synced) return;
  g_net.setX509Time((time_t)(nowUtcMs() / 1000));
#endif

  // Client id estable = node_id: la sesión persistente (clean_session=false)
  // guarda los mensajes en vuelo entre reconexiones.
  if (g_mqtt.connect(g_id.node_id, IOT_MQTT_USERNAME, IOT_MQTT_PASSWORD)) {
    Serial.printf("[mqtt] conectado; sesión previa=%s\n", g_mqtt.sessionPresent() ? "sí" : "no");
    publishStatus(true);
  } else {
    Serial.printf("[mqtt] conexión fallida: err=%d rc=%d\n", (int)g_mqtt.lastError(),
                  (int)g_mqtt.returnCode());
  }
}

static void drainBacklog() {
  for (int i = 0; i < IOT_DRAIN_PER_LOOP && g_mqtt.connected(); ++i) {
    auto* e = g_backlog.front();
    if (!e) break;
    DeliveryType type = (e->fresh && e->attempts == 0) ? DeliveryType::LIVE : DeliveryType::BACKLOG;
    size_t mlen = finishWithDelivery(g_msg, sizeof g_msg, e->body, e->len, type, e->attempts + 1);
    e->attempts++;
    // publish() con QoS 1 bloquea hasta PUBACK o timeout: true = el broker lo tiene.
    if (mlen && g_mqtt.publish(g_topic_telemetry, g_msg, (int)mlen, false, 1)) {
      g_backlog.pop();
    } else {
      Serial.printf("[mqtt] sin PUBACK (err=%d); queda en backlog (%u)\n",
                    (int)g_mqtt.lastError(), (unsigned)g_backlog.size());
      break;
    }
  }
  g_backlog.markAllStale();
}

// ---------------------------------------------------------------- Arduino

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.printf("\n[boot] nodo de referencia %s\n", IOT_FIRMWARE_VERSION);

  captureResetReason();
  g_id.node_id = IOT_NODE_ID;
  g_id.device_type_id = IOT_DEVICE_TYPE_ID;
  g_id.device_type_version = IOT_DEVICE_TYPE_VERSION;
  g_id.firmware = IOT_FIRMWARE_VERSION;
  g_id.reset_reason = g_reset_reason;

  if (!buildTopic(g_topic_telemetry, sizeof g_topic_telemetry, IOT_TENANT_ID, IOT_NODE_ID, "telemetry") ||
      !buildTopic(g_topic_status, sizeof g_topic_status, IOT_TENANT_ID, IOT_NODE_ID, "status") ||
      !isValidSlug(IOT_DEVICE_TYPE_ID)) {
    fatal("tenant_id, node_id o device_type inválidos (ADR-003 §2)");
  }

  {
    size_t worst = worstCaseTelemetryBody(g_id);
    if (worst == 0 || worst >= IOT_BODY_SLOT_BYTES) {
      fatal("IOT_BODY_SLOT_BYTES insuficiente para el peor caso de este nodo");
    }
  }

  initBootCounter();  // (1) antes de cualquier publicación

  // Last Will: status offline del arranque actual.
  char body[200];
  size_t blen = buildStatusBody(body, sizeof body, g_id, "{\"online\":false}");
  if (!blen || !finishWithDelivery(g_lwt, sizeof g_lwt, body, blen, DeliveryType::LIVE, 1)) {
    fatal("no se pudo construir el LWT");
  }

  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.begin(IOT_WIFI_SSID, IOT_WIFI_PASSWORD);
  initClock();

#if IOT_MQTT_TLS
#if defined(ESP32)
  g_net.setCACert(IOT_MQTT_CA_CERT);
#else
  g_net.setTrustAnchors(&g_ca);
  g_net.setBufferSizes(4096, 1024);
#endif
#endif
  g_mqtt.begin(IOT_MQTT_HOST, IOT_MQTT_PORT, g_net);
  g_mqtt.setWill(g_topic_status, g_lwt, true, 1);
  g_mqtt.setKeepAlive(IOT_MQTT_KEEPALIVE_S);
  g_mqtt.setCleanSession(false);
  g_mqtt.setTimeout(IOT_MQTT_TIMEOUT_MS);

  g_next_sample_due = uptimeMs();
  g_next_status_due = g_next_sample_due + IOT_STATUS_PERIOD_MS;
}

void loop() {
  handleClockSync();

  const uint64_t now = uptimeMs();
  if (now >= g_next_sample_due) {
    takeSample();
    g_next_sample_due += IOT_SAMPLE_PERIOD_MS;
    // Si el bucle se atrasó más de un periodo, se reprograma sin "recuperar"
    // tomas: una toma no hecha no consume sample_sequence.
    if (now > g_next_sample_due) g_next_sample_due = now + IOT_SAMPLE_PERIOD_MS;
  }

  ensureConnected();
  g_mqtt.loop();
  drainBacklog();

  if (g_mqtt.connected() && now >= g_next_status_due) {
    publishStatus(true);
    g_next_status_due = now + IOT_STATUS_PERIOD_MS;
  }
  delay(1);
}
