#include "identity_time.h"

namespace iot {

bool nextBootCounter(bool has_stored, uint64_t stored,
                     uint64_t provisioned_initial, uint64_t* next) {
  uint64_t candidate;
  if (has_stored) {
    if (stored >= kMaxSafeUint) return false;
    candidate = stored + 1;
    if (provisioned_initial > candidate) candidate = provisioned_initial;
  } else {
    candidate = provisioned_initial;
  }
  if (candidate > kMaxSafeUint) return false;
  *next = candidate;
  return true;
}

SampleTime sampleTime(const ClockState& clock, const ClockConfig& cfg,
                      uint64_t now_uptime_ms, int64_t now_utc_ms) {
  SampleTime t{};
  t.uptime_ms = now_uptime_ms;
  t.uncertainty_ms = -1;

  const bool plausible = now_utc_ms >= kMinPlausibleUtcMs &&
                         clock.last_sync_utc_ms >= kMinPlausibleUtcMs;
  if (!clock.synced || !plausible || now_uptime_ms < clock.last_sync_uptime_ms) {
    t.source = TimeSource::NONE;  // sin device_utc: el servidor no lo inventa
    return t;
  }

  const uint64_t age = now_uptime_ms - clock.last_sync_uptime_ms;
  t.source = age <= cfg.fresh_window_ms ? clock.sync_source : TimeSource::ESTIMATED;
  t.has_device_utc = true;
  t.device_utc_ms = now_utc_ms;
  t.has_last_sync = true;
  t.last_sync_utc_ms = clock.last_sync_utc_ms;
  t.uncertainty_ms = cfg.base_uncertainty_ms + cfg.drift_ppm * (double)age / 1e6;
  return t;
}

}  // namespace iot
