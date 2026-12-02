// Lógica pura de identidad y tiempo (sin Arduino), probada en el host.
#pragma once

#include <stdint.h>

#include "contract_v1.h"

namespace iot {

// ---------- boot_counter (ADR-003 §5) ----------
//
// - NVS con valor `stored`: el nuevo arranque es stored + 1.
// - NVS vacía: se usa el valor que entregó la plataforma al dar de alta el
//   nodo (`provisioned_initial`, > último conocido).
// - Si la plataforma provisiona un valor mayor que stored + 1 (re-alta), se
//   respeta: el contador nunca baja.
// Devuelve false si se agotaría el rango seguro (2^53 - 1): el nodo no debe
// publicar.
bool nextBootCounter(bool has_stored, uint64_t stored,
                     uint64_t provisioned_initial, uint64_t* next);

// ---------- Tiempo del dispositivo (ADR-003 §3-§4) ----------

struct ClockConfig {
  uint64_t fresh_window_ms;   // tras este tiempo sin sincronizar => ESTIMATED
  double base_uncertainty_ms; // error de la fuente al sincronizar
  double drift_ppm;           // deriva del oscilador (cristal típico 20-100 ppm)
};

struct ClockState {
  bool synced = false;             // hubo sincronización válida en ESTE arranque
  int64_t last_sync_utc_ms = 0;
  uint64_t last_sync_uptime_ms = 0;
  TimeSource sync_source = TimeSource::NTP;
};

// Límite inferior de un reloj creíble (2025-01-01T00:00:00Z). Un reloj por
// debajo se considera no sincronizado aunque el SDK diga lo contrario.
constexpr int64_t kMinPlausibleUtcMs = 1735689600000LL;

// Decide la fuente y la incertidumbre para una toma.
// `now_utc_ms` es el reloj del sistema (gettimeofday) en el instante de la toma.
SampleTime sampleTime(const ClockState& clock, const ClockConfig& cfg,
                      uint64_t now_uptime_ms, int64_t now_utc_ms);

}  // namespace iot
