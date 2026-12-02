#include "boot_store.h"

#include <Arduino.h>

#if defined(ESP32)
#include <Preferences.h>

namespace bootstore {

static const char* kNamespace = "iotnode";
static const char* kKey = "boot";

bool read(uint64_t* value) {
  Preferences p;
  if (!p.begin(kNamespace, true)) return false;  // no existe aún
  bool has = p.isKey(kKey);
  if (has) *value = p.getULong64(kKey, 0);
  p.end();
  return has;
}

bool writeVerified(uint64_t value) {
  Preferences p;
  if (!p.begin(kNamespace, false)) return false;
  size_t n = p.putULong64(kKey, value);  // nvs_commit incluido
  p.end();
  uint64_t back = 0;
  return n == sizeof(uint64_t) && read(&back) && back == value;
}

}  // namespace bootstore

#elif defined(ESP8266)
#include <EEPROM.h>

namespace bootstore {

struct __attribute__((packed)) Record {
  uint32_t magic;
  uint64_t boot;
  uint32_t crc;
};
static const uint32_t kMagic = 0x494F5442;  // "IOTB"
static const size_t kSize = 64;

static uint32_t crc32(const uint8_t* d, size_t n) {
  uint32_t c = 0xFFFFFFFF;
  for (size_t i = 0; i < n; ++i) {
    c ^= d[i];
    for (int k = 0; k < 8; ++k) c = (c >> 1) ^ (0xEDB88320 & (0 - (c & 1)));
  }
  return ~c;
}

static uint32_t recordCrc(const Record& r) {
  return crc32(reinterpret_cast<const uint8_t*>(&r), offsetof(Record, crc));
}

bool read(uint64_t* value) {
  EEPROM.begin(kSize);
  Record r;
  EEPROM.get(0, r);
  EEPROM.end();
  if (r.magic != kMagic || r.crc != recordCrc(r)) return false;
  *value = r.boot;
  return true;
}

bool writeVerified(uint64_t value) {
  Record r{kMagic, value, 0};
  r.crc = recordCrc(r);
  EEPROM.begin(kSize);
  EEPROM.put(0, r);
  bool ok = EEPROM.commit();
  EEPROM.end();
  uint64_t back = 0;
  return ok && read(&back) && back == value;
}

}  // namespace bootstore

#else
#error "Plataforma no soportada: implementa boot_store para tu MCU."
#endif
