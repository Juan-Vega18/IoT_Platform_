#include "contract_v1.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

namespace iot {

namespace {

// Escritor acotado: si algo no cabe, queda en estado de error y todo devuelve 0.
struct Writer {
  char* out;
  size_t cap;
  size_t len = 0;
  bool ok = true;

  Writer(char* o, size_t c) : out(o), cap(c) {
    if (cap == 0 || out == nullptr) ok = false;
    else out[0] = '\0';
  }

  void raw(const char* s, size_t n) {
    if (!ok) return;
    if (len + n + 1 > cap) { ok = false; return; }
    memcpy(out + len, s, n);
    len += n;
    out[len] = '\0';
  }
  void raw(const char* s) { raw(s, strlen(s)); }

  void u64(uint64_t v) {
    char buf[24];
    size_t n = formatU64(v, buf, sizeof buf);
    if (n == 0) { ok = false; return; }
    raw(buf, n);
  }

  // Cadena JSON. Solo se admiten caracteres imprimibles ASCII; el resto se
  // sustituye por '_' (identificadores de firmware y motivo de reinicio).
  void str(const char* s, size_t max_len) {
    raw("\"");
    size_t n = 0;
    for (const char* p = s; *p && ok; ++p, ++n) {
      if (n >= max_len) { ok = false; return; }
      char c = *p;
      if (c == '"' || c == '\\') { char e[2] = {'\\', c}; raw(e, 2); }
      else if (c < 0x20 || c > 0x7e) raw("_", 1);
      else raw(&c, 1);
    }
    raw("\"");
  }

  void utc(int64_t ms) {
    char buf[32];
    size_t n = formatUtcMs(ms, buf, sizeof buf);
    if (n == 0) { ok = false; return; }
    raw("\"");
    raw(buf, n);
    raw("\"");
  }

  void num(double v) {
    if (!isfinite(v)) { raw("null"); return; }
    char buf[32];
    // %.7g: no inventa dígitos más allá de la precisión de un float de sensor.
    int n = snprintf(buf, sizeof buf, "%.7g", v);
    if (n <= 0 || (size_t)n >= sizeof buf) { ok = false; return; }
    raw(buf, (size_t)n);
  }

  size_t done() const { return ok ? len : 0; }
};

// Días desde 1970-01-01 -> fecha civil (H. Hinnant, dominio público).
void civilFromDays(int64_t z, int64_t* y, unsigned* m, unsigned* d) {
  z += 719468;
  const int64_t era = (z >= 0 ? z : z - 146096) / 146097;
  const unsigned doe = (unsigned)(z - era * 146097);
  const unsigned yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
  const int64_t yy = (int64_t)yoe + era * 400;
  const unsigned doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
  const unsigned mp = (5 * doy + 2) / 153;
  *d = doy - (153 * mp + 2) / 5 + 1;
  *m = mp < 10 ? mp + 3 : mp - 9;
  *y = yy + (*m <= 2);
}

bool envelopeHead(Writer& w, const NodeIdentity& id, const char* message_type) {
  if (!isValidSlug(id.node_id) || !isValidSlug(id.device_type_id)) return false;
  if (id.device_type_version < 1 || id.device_type_version > 2147483647UL) return false;
  if (id.boot_counter > kMaxSafeUint) return false;

  w.raw("{\"schema_version\":\"1.0\",\"message_type\":\"");
  w.raw(message_type);
  w.raw("\",\"device_type\":{\"id\":\"");
  w.raw(id.device_type_id);
  w.raw("\",\"version\":");
  w.u64(id.device_type_version);
  w.raw("},\"node\":{\"id\":\"");
  w.raw(id.node_id);
  w.raw("\",\"boot_counter\":");
  w.u64(id.boot_counter);
  if (id.firmware && id.firmware[0]) { w.raw(",\"firmware\":"); w.str(id.firmware, 64); }
  if (id.reset_reason && id.reset_reason[0]) { w.raw(",\"reset_reason\":"); w.str(id.reset_reason, 64); }
  w.raw("}");
  return w.ok;
}

}  // namespace

const char* timeSourceName(TimeSource s) {
  switch (s) {
    case TimeSource::NTP: return "NTP";
    case TimeSource::GPS: return "GPS";
    case TimeSource::RTC: return "RTC";
    case TimeSource::ESTIMATED: return "ESTIMATED";
    case TimeSource::NONE: return "NONE";
  }
  return "NONE";
}

const char* deliveryTypeName(DeliveryType d) {
  return d == DeliveryType::LIVE ? "LIVE" : "BACKLOG";
}

const char* sensorStatusName(SensorStatus s) {
  switch (s) {
    case SensorStatus::OK: return "OK";
    case SensorStatus::NOT_PRESENT: return "NOT_PRESENT";
    case SensorStatus::READ_ERROR: return "READ_ERROR";
    case SensorStatus::OUT_OF_RANGE: return "OUT_OF_RANGE";
  }
  return "READ_ERROR";
}

bool isValidSlug(const char* s) {
  if (s == nullptr) return false;
  size_t n = strlen(s);
  if (n < 3 || n > 64) return false;
  for (size_t i = 0; i < n; ++i) {
    char c = s[i];
    bool alnum = (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9');
    if (i == 0 ? !alnum : !(alnum || c == '-')) return false;
  }
  return true;
}

size_t formatU64(uint64_t v, char* out, size_t cap) {
  char tmp[21];
  size_t n = 0;
  do { tmp[n++] = (char)('0' + (v % 10)); v /= 10; } while (v != 0);
  if (n + 1 > cap) return 0;
  for (size_t i = 0; i < n; ++i) out[i] = tmp[n - 1 - i];
  out[n] = '\0';
  return n;
}

size_t formatUtcMs(int64_t unix_ms, char* out, size_t cap) {
  if (unix_ms < 0) return 0;
  int64_t secs = unix_ms / 1000;
  unsigned ms = (unsigned)(unix_ms % 1000);
  int64_t days = secs / 86400;
  unsigned sod = (unsigned)(secs % 86400);
  int64_t y; unsigned mo, d;
  civilFromDays(days, &y, &mo, &d);
  if (y > 9999) return 0;
  int n = snprintf(out, cap, "%04u-%02u-%02uT%02u:%02u:%02u.%03uZ", (unsigned)y,
                   mo, d, sod / 3600, (sod / 60) % 60, sod % 60, ms);
  if (n <= 0 || (size_t)n >= cap) return 0;
  return (size_t)n;
}

size_t buildTelemetryBody(char* out, size_t cap, const NodeIdentity& id,
                          const SampleMeta& meta, const SampleTime& t,
                          const char* data_json) {
  Writer w(out, cap);
  if (meta.sample_sequence > kMaxSafeUint || t.uptime_ms > kMaxSafeUint) return 0;
  // ADR-003 §4: NONE sin device_utc; cualquier otra fuente con device_utc.
  if ((t.source == TimeSource::NONE) == t.has_device_utc) return 0;
  if (data_json == nullptr || data_json[0] != '{') return 0;
  if (!envelopeHead(w, id, "telemetry")) return 0;

  w.raw(",\"sampling\":{\"sample_sequence\":");
  w.u64(meta.sample_sequence);
  if (meta.period_ms > 0) { w.raw(",\"period_ms\":"); w.u64(meta.period_ms); }
  w.raw("},\"time\":{\"source\":\"");
  w.raw(timeSourceName(t.source));
  w.raw("\"");
  if (t.has_device_utc) { w.raw(",\"device_utc\":"); w.utc(t.device_utc_ms); }
  w.raw(",\"uptime_ms\":");
  w.u64(t.uptime_ms);
  if (t.has_last_sync) { w.raw(",\"last_sync_utc\":"); w.utc(t.last_sync_utc_ms); }
  if (t.uncertainty_ms >= 0) { w.raw(",\"uncertainty_ms\":"); w.num(t.uncertainty_ms); }
  w.raw("},\"data\":");
  w.raw(data_json);
  return w.done();
}

size_t buildStatusBody(char* out, size_t cap, const NodeIdentity& id,
                       const char* data_json) {
  Writer w(out, cap);
  if (data_json == nullptr || data_json[0] != '{') return 0;
  if (!envelopeHead(w, id, "status")) return 0;
  w.raw(",\"data\":");
  w.raw(data_json);
  return w.done();
}

size_t finishWithDelivery(char* out, size_t cap, const char* body,
                          size_t body_len, DeliveryType type, uint32_t attempt) {
  if (attempt < 1 || attempt > 2147483647UL || body_len == 0) return 0;
  Writer w(out, cap);
  w.raw(body, body_len);
  w.raw(",\"delivery\":{\"type\":\"");
  w.raw(deliveryTypeName(type));
  w.raw("\",\"attempt\":");
  w.u64(attempt);
  w.raw("}}");
  return w.done();
}

size_t buildGenericEnvData(char* out, size_t cap, double temperature_c,
                           double relative_humidity_pct, double pressure_pa,
                           SensorStatus status) {
  Writer w(out, cap);
  // El esquema generic-env exige temperature_c (null = sin lectura válida).
  w.raw("{\"temperature_c\":");
  w.num(temperature_c);
  if (!isnan(relative_humidity_pct)) { w.raw(",\"relative_humidity_pct\":"); w.num(relative_humidity_pct); }
  if (!isnan(pressure_pa)) { w.raw(",\"pressure_pa\":"); w.num(pressure_pa); }
  w.raw(",\"sensor_status\":\"");
  w.raw(sensorStatusName(status));
  w.raw("\"}");
  return w.done();
}

size_t worstCaseTelemetryBody(const NodeIdentity& id) {
  char data[192];
  char body[1536];
  size_t dl = buildGenericEnvData(data, sizeof data, -1.234567e+100, -1.234567e+100,
                                  -1.234567e+100, SensorStatus::OUT_OF_RANGE);
  SampleTime t{};
  t.source = TimeSource::ESTIMATED;
  t.has_device_utc = true;
  t.device_utc_ms = 253402300799999LL;  // 9999-12-31T23:59:59.999Z
  t.uptime_ms = kMaxSafeUint;
  t.has_last_sync = true;
  t.last_sync_utc_ms = 253402300799999LL;
  t.uncertainty_ms = 1.234567e+100;  // anchura máxima de %.7g
  NodeIdentity w = id;
  w.boot_counter = kMaxSafeUint;
  return dl ? buildTelemetryBody(body, sizeof body, w, SampleMeta{kMaxSafeUint, 4294967295UL},
                                 t, data)
            : 0;
}

size_t buildTopic(char* out, size_t cap, const char* tenant_id,
                  const char* node_id, const char* kind) {
  if (!isValidSlug(tenant_id) || !isValidSlug(node_id)) return 0;
  Writer w(out, cap);
  w.raw("iot/v1/");
  w.raw(tenant_id);
  w.raw("/");
  w.raw(node_id);
  w.raw("/");
  w.raw(kind);
  return w.done();
}

}  // namespace iot
