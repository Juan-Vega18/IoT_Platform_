// Contrato v1 (ADR-003): construcción del sobre JSON sin librería JSON y sin
// memoria dinámica. Código puro (sin Arduino) para poder probarlo en el host.
//
// Regla de reenvío (ADR-003 §5.3): el "cuerpo" de una observación (todo menos
// `delivery`) se serializa UNA vez al tomar la muestra y se guarda tal cual en
// el backlog. Cada intento de publicación añade solo `delivery`, así los bytes
// de la observación son idénticos en todos los reenvíos.
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace iot {

// Máximo entero seguro en JSON (2^53 - 1), ADR-003 §3.
constexpr uint64_t kMaxSafeUint = 9007199254740991ULL;

enum class TimeSource : uint8_t { NTP, GPS, RTC, ESTIMATED, NONE };
enum class DeliveryType : uint8_t { LIVE, BACKLOG };

const char* timeSourceName(TimeSource s);
const char* deliveryTypeName(DeliveryType d);

// Identidad estable durante todo el arranque.
struct NodeIdentity {
  const char* node_id;          // slug asignado por la plataforma
  const char* device_type_id;   // slug del tipo de dispositivo
  uint32_t device_type_version; // >= 1
  uint64_t boot_counter;        // persistido en NVS ANTES de publicar
  const char* firmware;         // opcional (nullptr = se omite)
  const char* reset_reason;     // opcional (nullptr = se omite)
};

// Tiempo del dispositivo en el instante de la toma (no del envío).
struct SampleTime {
  TimeSource source;
  bool has_device_utc;          // false obligatorio si source == NONE
  int64_t device_utc_ms;        // ms Unix UTC
  uint64_t uptime_ms;
  bool has_last_sync;
  int64_t last_sync_utc_ms;
  double uncertainty_ms;        // < 0 => se omite
};

struct SampleMeta {
  uint64_t sample_sequence;     // 0,1,2... por arranque
  uint32_t period_ms;           // 0 => se omite
};

// ^[a-z0-9][a-z0-9-]{2,63}$
bool isValidSlug(const char* s);

// Escribe "YYYY-MM-DDTHH:MM:SS.mmmZ". Devuelve longitud o 0 si no cabe o el
// instante es anterior a 1970.
size_t formatUtcMs(int64_t unix_ms, char* out, size_t cap);

// Decimal de un uint64 sin depender de %llu (no siempre disponible en newlib-nano).
size_t formatU64(uint64_t v, char* out, size_t cap);

// Cuerpo de telemetría: '{' + todos los campos salvo delivery, SIN la llave de
// cierre. `data_json` debe ser un objeto JSON ya serializado.
// Devuelve la longitud, o 0 si no cabe o algún campo viola el contrato
// (slug inválido, contador fuera de rango, NONE con device_utc, etc.).
size_t buildTelemetryBody(char* out, size_t cap, const NodeIdentity& id,
                          const SampleMeta& meta, const SampleTime& t,
                          const char* data_json);

// Cuerpo de status (ADR-003 §8): sin sampling ni time.
size_t buildStatusBody(char* out, size_t cap, const NodeIdentity& id,
                       const char* data_json);

// Mensaje final = cuerpo + ',"delivery":{...}}'. `attempt` >= 1.
size_t finishWithDelivery(char* out, size_t cap, const char* body,
                          size_t body_len, DeliveryType type, uint32_t attempt);

// data del tipo generic-env v1. NaN/Inf => null.
enum class SensorStatus : uint8_t { OK, NOT_PRESENT, READ_ERROR, OUT_OF_RANGE };
const char* sensorStatusName(SensorStatus s);
size_t buildGenericEnvData(char* out, size_t cap, double temperature_c,
                           double relative_humidity_pct, double pressure_pa,
                           SensorStatus status);

// Longitud del cuerpo de telemetría más largo posible para esta identidad
// (contadores al máximo, todos los campos opcionales, data generic-env más
// larga). El firmware la compara al arrancar con el tamaño de la ranura del
// backlog: si no cabe, no arranca (mejor que perder muestras en marcha).
size_t worstCaseTelemetryBody(const NodeIdentity& id);

// Topic iot/v1/{tenant}/{node}/{kind}. 0 si algún slug es inválido.
size_t buildTopic(char* out, size_t cap, const char* tenant_id,
                  const char* node_id, const char* kind);

}  // namespace iot
