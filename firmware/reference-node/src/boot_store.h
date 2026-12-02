// Persistencia del boot_counter en memoria no volátil.
//   ESP32:   NVS (Preferences), espacio "iotnode", clave "boot".
//   ESP8266: EEPROM emulada en flash, registro con magia + CRC32.
// Ambas sobreviven a un reflasheo normal; solo un borrado completo de flash
// las vacía (ver ADR-003 §5.4 y IOT_INITIAL_BOOT_COUNTER).
#pragma once

#include <stdint.h>

namespace bootstore {

// true si hay un valor válido guardado.
bool read(uint64_t* value);

// Escribe y vuelve a leer para verificar. true solo si el valor leído coincide.
bool writeVerified(uint64_t value);

}  // namespace bootstore
