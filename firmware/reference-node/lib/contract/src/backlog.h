// Backlog local en RAM: cola FIFO de cuerpos de observación ya serializados.
//
// - Una entrada solo sale de la cola tras PUBACK (QoS 1) del broker.
// - Si la cola se llena, se descarta la entrada MÁS ANTIGUA y se cuenta en
//   `dropped()`. Nunca es silencioso: el nodo lo publica en `status` y el
//   servidor lo verá como GAP en `sample_sequence` (ADR-004).
// - Sin memoria dinámica: N ranuras de SLOT bytes.
#pragma once

#include <stddef.h>
#include <stdint.h>
#include <string.h>

namespace iot {

template <size_t N, size_t SLOT>
class Backlog {
 public:
  struct Entry {
    char body[SLOT];
    uint16_t len;
    uint32_t attempts;  // intentos de publicación ya hechos
    bool fresh;         // tomada en este ciclo y aún no intentada => LIVE
  };

  static_assert(N > 0, "Backlog vacío");
  static_assert(SLOT <= 65535, "SLOT demasiado grande");

  // Copia el cuerpo. Devuelve false si no cabe en una ranura (no se encola:
  // el llamador debe tratarlo como error de configuración, no como pérdida).
  bool push(const char* body, size_t len) {
    if (len == 0 || len >= SLOT) return false;
    if (count_ == N) {  // lleno: se pierde la más antigua, contada
      head_ = (head_ + 1) % N;
      --count_;
      ++dropped_;
    }
    Entry& e = slots_[(head_ + count_) % N];
    memcpy(e.body, body, len);
    e.body[len] = '\0';
    e.len = (uint16_t)len;
    e.attempts = 0;
    e.fresh = true;
    ++count_;
    return true;
  }

  Entry* front() { return count_ ? &slots_[head_] : nullptr; }

  void pop() {
    if (!count_) return;
    head_ = (head_ + 1) % N;
    --count_;
  }

  // Tras cada ciclo: lo que no salió ya no es LIVE.
  void markAllStale() {
    for (size_t i = 0; i < count_; ++i) slots_[(head_ + i) % N].fresh = false;
  }

  size_t size() const { return count_; }
  static constexpr size_t capacity() { return N; }
  uint32_t dropped() const { return dropped_; }

 private:
  Entry slots_[N];
  size_t head_ = 0;
  size_t count_ = 0;
  uint32_t dropped_ = 0;
};

}  // namespace iot
