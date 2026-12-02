// Tests del núcleo del firmware en el host (g++), sin Arduino ni framework.
//   ver tools/host_test.sh (compila con g++ y valida con Python)
// Escribe en <dir_salida> los mensajes generados; tools/validate_messages.py
// los valida contra docs/contracts/v1 (envelope + generic-env).
#include <math.h>
#include <stdio.h>
#include <string.h>

#include <string>

#include "backlog.h"
#include "contract_v1.h"
#include "identity_time.h"

using namespace iot;

static int g_fail = 0, g_pass = 0;
#define CHECK(c)                                                    \
  do {                                                              \
    if (c) ++g_pass;                                                \
    else { ++g_fail; fprintf(stderr, "FALLO %s:%d: %s\n", __FILE__, __LINE__, #c); } \
  } while (0)

static const char* g_out_dir = nullptr;
static void emit(const char* name, const char* msg, size_t len) {
  if (!g_out_dir) return;
  std::string p = std::string(g_out_dir) + "/" + name + ".json";
  FILE* f = fopen(p.c_str(), "wb");
  if (!f) { ++g_fail; return; }
  fwrite(msg, 1, len, f);
  fclose(f);
}

static NodeIdentity ident(uint64_t boot) {
  return NodeIdentity{"lab-a-node-001", "generic-env", 1, boot, "ref-node-0.1.0", "POWERON"};
}

static const ClockConfig kCfg{3600000ULL, 50.0, 100.0};
static const int64_t kSync = 1796224800000LL;  // 2026-12-02T15:20:00Z

static void testSlug() {
  CHECK(isValidSlug("lab-a-node-001"));
  CHECK(isValidSlug("abc"));
  CHECK(!isValidSlug("ab"));
  CHECK(!isValidSlug("-abc"));
  CHECK(!isValidSlug("Lab-a"));
  CHECK(!isValidSlug("a/b+c"));
  CHECK(!isValidSlug(nullptr));
  std::string s65(65, 'a');
  CHECK(!isValidSlug(s65.c_str()));
  CHECK(isValidSlug(std::string(64, 'a').c_str()));
}

static void testFormat() {
  char b[40];
  CHECK(formatUtcMs(0, b, sizeof b) && strcmp(b, "1970-01-01T00:00:00.000Z") == 0);
  CHECK(formatUtcMs(1796224800123LL, b, sizeof b) && strcmp(b, "2026-12-02T15:20:00.123Z") == 0);
  CHECK(formatUtcMs(951782400000LL, b, sizeof b) && strcmp(b, "2000-02-29T00:00:00.000Z") == 0);
  CHECK(formatUtcMs(-1, b, sizeof b) == 0);
  CHECK(formatUtcMs(0, b, 10) == 0);
  CHECK(formatU64(kMaxSafeUint, b, sizeof b) && strcmp(b, "9007199254740991") == 0);
  CHECK(formatU64(0, b, sizeof b) && strcmp(b, "0") == 0);
  CHECK(formatU64(123, b, 3) == 0);
}

static void testBootCounter() {
  uint64_t n = 99;
  CHECK(nextBootCounter(false, 0, 0, &n) && n == 0);         // nodo nuevo
  CHECK(nextBootCounter(true, 11, 0, &n) && n == 12);        // arranque normal
  CHECK(nextBootCounter(false, 0, 40, &n) && n == 40);       // NVS borrada, re-alta
  CHECK(nextBootCounter(true, 11, 40, &n) && n == 40);       // re-alta con valor mayor
  CHECK(nextBootCounter(true, 50, 40, &n) && n == 51);       // nunca baja
  CHECK(!nextBootCounter(true, kMaxSafeUint, 0, &n));        // rango agotado
  CHECK(!nextBootCounter(false, 0, kMaxSafeUint + 1, &n));
}

static void testTime() {
  ClockState c;
  SampleTime t = sampleTime(c, kCfg, 1000, kSync);
  CHECK(t.source == TimeSource::NONE && !t.has_device_utc && t.uptime_ms == 1000);

  c.synced = true;
  c.last_sync_utc_ms = kSync;
  c.last_sync_uptime_ms = 10000;
  t = sampleTime(c, kCfg, 20000, kSync + 10000);
  CHECK(t.source == TimeSource::NTP && t.has_device_utc && t.device_utc_ms == kSync + 10000);
  CHECK(t.has_last_sync && t.last_sync_utc_ms == kSync);
  CHECK(fabs(t.uncertainty_ms - 51.0) < 1e-9);  // 50 + 100 ppm * 10 s

  t = sampleTime(c, kCfg, 10000 + 3600001, kSync + 3600001);
  CHECK(t.source == TimeSource::ESTIMATED && t.has_device_utc);

  t = sampleTime(c, kCfg, 20000, 1000);  // reloj absurdo (1970)
  CHECK(t.source == TimeSource::NONE && !t.has_device_utc);
}

static void testEnvelopes() {
  char data[160], body[1024], msg[1100];
  size_t dl = buildGenericEnvData(data, sizeof data, NAN, NAN, NAN, SensorStatus::NOT_PRESENT);
  CHECK(dl > 0 && strcmp(data, "{\"temperature_c\":null,\"sensor_status\":\"NOT_PRESENT\"}") == 0);

  // 1) Sin reloj (ESP8266 recién encendido).
  ClockState c;
  SampleTime t = sampleTime(c, kCfg, 3600123, 0);
  size_t bl = buildTelemetryBody(body, sizeof body, ident(12), SampleMeta{0, 5000}, t, data);
  CHECK(bl > 0);
  size_t ml = finishWithDelivery(msg, sizeof msg, body, bl, DeliveryType::LIVE, 1);
  CHECK(ml > 0 && msg[ml - 1] == '}');
  CHECK(strstr(msg, "device_utc") == nullptr);
  emit("telemetry-none-live", msg, ml);

  // 2) NTP con lectura completa.
  c.synced = true;
  c.last_sync_utc_ms = kSync;
  c.last_sync_uptime_ms = 1000;
  t = sampleTime(c, kCfg, 61000, kSync + 60000);
  dl = buildGenericEnvData(data, sizeof data, 21.43, 48.2, 101325.0, SensorStatus::OK);
  bl = buildTelemetryBody(body, sizeof body, ident(12), SampleMeta{1, 5000}, t, data);
  ml = finishWithDelivery(msg, sizeof msg, body, bl, DeliveryType::LIVE, 1);
  CHECK(bl > 0 && ml > 0);
  emit("telemetry-ntp-live", msg, ml);

  // 3) Reenvío desde backlog: mismos bytes de observación, solo cambia delivery.
  std::string live(msg, ml);
  ml = finishWithDelivery(msg, sizeof msg, body, bl, DeliveryType::BACKLOG, 3);
  std::string again(msg, ml);
  size_t cut = live.find(",\"delivery\":");
  CHECK(cut != std::string::npos && again.compare(0, cut, live, 0, cut) == 0);
  emit("telemetry-ntp-backlog", msg, ml);

  // 4) ESTIMATED con lectura fallida.
  t = sampleTime(c, kCfg, 1000 + 7200000, kSync + 7200000);
  dl = buildGenericEnvData(data, sizeof data, NAN, INFINITY, NAN, SensorStatus::READ_ERROR);
  CHECK(strstr(data, "Infinity") == nullptr && strstr(data, "inf") == nullptr);
  bl = buildTelemetryBody(body, sizeof body, ident(12), SampleMeta{2, 5000}, t, data);
  ml = finishWithDelivery(msg, sizeof msg, body, bl, DeliveryType::BACKLOG, 1);
  CHECK(bl > 0 && ml > 0 && strstr(msg, "\"ESTIMATED\""));
  emit("telemetry-estimated-backlog", msg, ml);

  // 5) Peor caso de tamaño: contadores máximos, todos los campos -> cabe en la ranura.
  NodeIdentity big{"a234567890123456789012345678901234567890123456789012345678901234",
                   "generic-env", 1, kMaxSafeUint,
                   "1234567890123456789012345678901234567890123456789012345678901234",
                   "1234567890123456789012345678901234567890123456789012345678901234"};
  SampleTime tmax = t;
  tmax.uptime_ms = kMaxSafeUint;
  tmax.uncertainty_ms = 123456789.123;
  dl = buildGenericEnvData(data, sizeof data, -123.456789, 99.999999, 123456.789, SensorStatus::OUT_OF_RANGE);
  CHECK(dl > 0);
  bl = buildTelemetryBody(body, sizeof body, big, SampleMeta{kMaxSafeUint, 4294967295UL}, tmax, data);
  CHECK(bl > 0 && bl < 896);  // ranura por defecto del ESP32
  ml = finishWithDelivery(msg, sizeof msg, body, bl, DeliveryType::BACKLOG, 2147483647UL);
  CHECK(ml > 0 && ml + 145 + 8 < 1280);  // + topic máximo + cabecera MQTT < búfer
  // Con identificadores realistas, el peor caso cabe en la ranura del ESP8266.
  CHECK(worstCaseTelemetryBody(ident(kMaxSafeUint)) < 640);
  emit("telemetry-worst-case", msg, ml);
  printf("peor caso: cuerpo %zu B, mensaje %zu B\n", bl, ml);

  // 6) Rechazos en origen (el nodo no debe emitir un sobre inválido).
  SampleTime bad = t;
  bad.source = TimeSource::NONE;  // NONE con device_utc
  CHECK(buildTelemetryBody(body, sizeof body, ident(12), SampleMeta{3, 0}, bad, data) == 0);
  NodeIdentity badid = ident(12);
  badid.node_id = "Nodo 1";
  CHECK(buildTelemetryBody(body, sizeof body, badid, SampleMeta{3, 0}, t, data) == 0);
  CHECK(buildTelemetryBody(body, sizeof body, ident(kMaxSafeUint + 1), SampleMeta{3, 0}, t, data) == 0);
  CHECK(buildTelemetryBody(body, 64, ident(12), SampleMeta{3, 0}, t, data) == 0);  // no cabe
  CHECK(finishWithDelivery(msg, sizeof msg, body, bl, DeliveryType::LIVE, 0) == 0);

  // 7) Status y LWT.
  bl = buildStatusBody(body, sizeof body, ident(12), "{\"online\":false}");
  ml = finishWithDelivery(msg, sizeof msg, body, bl, DeliveryType::LIVE, 1);
  CHECK(bl > 0 && ml > 0 && strstr(msg, "sampling") == nullptr);
  emit("status-lwt", msg, ml);

  // 8) Caracteres no seguros en firmware/reset_reason se neutralizan.
  NodeIdentity esc = ident(1);
  esc.firmware = "v\"1\\x\n";
  bl = buildStatusBody(body, sizeof body, esc, "{\"online\":true}");
  ml = finishWithDelivery(msg, sizeof msg, body, bl, DeliveryType::LIVE, 1);
  CHECK(ml > 0 && strstr(msg, "\"firmware\":\"v\\\"1\\\\x_\""));
  emit("status-escaped", msg, ml);

  char topic[128];
  CHECK(buildTopic(topic, sizeof topic, "lab-a", "lab-a-node-001", "telemetry") &&
        strcmp(topic, "iot/v1/lab-a/lab-a-node-001/telemetry") == 0);
  CHECK(buildTopic(topic, sizeof topic, "lab+a", "lab-a-node-001", "telemetry") == 0);
}

static void testBacklog() {
  Backlog<3, 16> b;
  CHECK(b.size() == 0 && b.front() == nullptr);
  CHECK(b.push("a0", 2) && b.push("a1", 2) && b.push("a2", 2));
  CHECK(b.front()->fresh && b.front()->attempts == 0);
  b.markAllStale();
  CHECK(!b.front()->fresh);
  CHECK(b.push("a3", 2));  // lleno: cae a0, contado
  CHECK(b.size() == 3 && b.dropped() == 1 && strcmp(b.front()->body, "a1") == 0);
  b.pop();
  CHECK(strcmp(b.front()->body, "a2") == 0);
  b.pop();
  CHECK(strcmp(b.front()->body, "a3") == 0 && b.front()->fresh);
  b.pop();
  b.pop();  // pop en vacío no hace nada
  CHECK(b.size() == 0);
  CHECK(!b.push("0123456789abcdef", 16));  // no cabe en la ranura: no se encola
  CHECK(b.size() == 0 && b.dropped() == 1);
}

int main(int argc, char** argv) {
  if (argc > 1) g_out_dir = argv[1];
  testSlug();
  testFormat();
  testBootCounter();
  testTime();
  testEnvelopes();
  testBacklog();
  printf("%d comprobaciones OK, %d fallos\n", g_pass, g_fail);
  return g_fail ? 1 : 0;
}
