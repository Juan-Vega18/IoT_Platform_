// Estado de formulario de la ficha del nodo (todo texto) ↔ NodeProfileIn de la API.
import type { NodeProfileIn, Platform } from '../api/onboarding'

export type SensorRow = { model: string; field: string; unit: string }
export type ProfileForm = {
  platform: Platform | ''
  board: string
  mcu_model: string
  mcu_revision: string
  firmware_version: string
  sensors: SensorRow[]
  site: string
  room: string
  description: string
  latitude: string
  longitude: string
  conn_kind: NodeProfileIn['connectivity']['kind']
  network_quality: 'stable' | 'intermittent' | 'unknown'
  network_name: string
  rssi: string
  power_source: 'mains' | 'usb' | 'battery' | 'solar' | 'poe' | 'other'
  battery_mah: string
  has_backup: boolean
  period_s: string
  clock_source: 'NTP' | 'GPS' | 'RTC' | 'ESTIMATED' | 'NONE'
  notes: string
}

export const DEFAULTS: Record<string, Partial<ProfileForm>> = {
  esp32: { board: 'ESP32-DevKitC V4', mcu_model: 'ESP32-WROOM-32E', conn_kind: 'wifi', power_source: 'usb', clock_source: 'NTP', firmware_version: 'ref-node-0.1.0' },
  esp8266: { board: 'NodeMCU v3', mcu_model: 'ESP-12E (ESP8266EX)', conn_kind: 'wifi', power_source: 'usb', clock_source: 'NTP', firmware_version: 'ref-node-0.1.0' },
  'raspberry-pi': { board: 'Raspberry Pi 4 Model B', mcu_model: 'BCM2711', conn_kind: 'ethernet', power_source: 'mains', clock_source: 'NTP' },
  arduino: { board: 'Arduino Uno R4 WiFi', mcu_model: 'Renesas RA4M1 + ESP32-S3', conn_kind: 'wifi', power_source: 'usb', clock_source: 'NTP' },
  stm32: { board: 'Nucleo-F401RE', mcu_model: 'STM32F401RE', conn_kind: 'cellular', power_source: 'battery', clock_source: 'RTC' },
  rp2040: { board: 'Raspberry Pi Pico W', mcu_model: 'RP2040 + CYW43439', conn_kind: 'wifi', power_source: 'usb', clock_source: 'NTP' },
  other: { conn_kind: 'wifi', power_source: 'other', clock_source: 'NONE' },
}

export function emptyForm(): ProfileForm {
  return {
    platform: '', board: '', mcu_model: '', mcu_revision: '', firmware_version: '',
    sensors: [], site: '', room: '', description: '', latitude: '', longitude: '',
    conn_kind: 'wifi', network_quality: 'unknown', network_name: '', rssi: '',
    power_source: 'usb', battery_mah: '', has_backup: false, period_s: '5', clock_source: 'NTP', notes: '',
  }
}

const t = (s: string) => s.trim() || undefined
const num = (s: string) => (s.trim() === '' ? undefined : Number(s.replace(',', '.')))

export function formErrors(f: ProfileForm): Record<string, string> {
  const e: Record<string, string> = {}
  if (!f.platform) e.platform = 'Elige la plataforma.'
  const lat = num(f.latitude), lon = num(f.longitude)
  if (lat !== undefined && !(lat >= -90 && lat <= 90)) e.latitude = 'Entre -90 y 90.'
  if (lon !== undefined && !(lon >= -180 && lon <= 180)) e.longitude = 'Entre -180 y 180.'
  const p = num(f.period_s)
  if (p === undefined || !(p >= 0.01 && p <= 86400)) e.period_s = 'Entre 0,01 s y 86 400 s (un día).'
  const rssi = num(f.rssi)
  if (rssi !== undefined && !(Number.isInteger(rssi) && rssi >= -130 && rssi <= 0)) e.rssi = 'Un entero entre -130 y 0 dBm.'
  const mah = num(f.battery_mah)
  if (mah !== undefined && !(Number.isInteger(mah) && mah > 0)) e.battery_mah = 'Un entero positivo.'
  f.sensors.forEach((s, i) => {
    if (!s.model.trim()) e[`sensor.${i}`] = 'Escribe el modelo del sensor o quita la fila.'
    else if (s.field && !/^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(s.field)) e[`sensor.${i}`] = 'El campo usa letras, dígitos y _ (como en data).'
  })
  return e
}

export function toProfile(f: ProfileForm): NodeProfileIn {
  return {
    profile_schema: 1,
    hardware: {
      platform: (f.platform || 'other') as Platform,
      board: t(f.board), mcu_model: t(f.mcu_model), mcu_revision: t(f.mcu_revision), firmware_version: t(f.firmware_version),
    },
    sensors: f.sensors.filter((s) => s.model.trim()).map((s) => ({ model: s.model.trim(), field: t(s.field), unit: t(s.unit) })),
    location: { site: t(f.site), room: t(f.room), description: t(f.description), latitude: num(f.latitude), longitude: num(f.longitude) },
    connectivity: { kind: f.conn_kind, network_quality: f.network_quality, network_name: t(f.network_name), expected_rssi_dbm: num(f.rssi) },
    power: { source: f.power_source, battery_capacity_mah: num(f.battery_mah), has_backup: f.has_backup },
    sampling: { period_ms: Math.round((num(f.period_s) ?? 5) * 1000), clock_source: f.clock_source },
    notes: t(f.notes),
  }
}

export function fromProfile(p: NodeProfileIn): ProfileForm {
  const s = (v: unknown) => (v === undefined || v === null ? '' : String(v))
  return {
    platform: p.hardware.platform,
    board: s(p.hardware.board), mcu_model: s(p.hardware.mcu_model), mcu_revision: s(p.hardware.mcu_revision), firmware_version: s(p.hardware.firmware_version),
    sensors: (p.sensors ?? []).map((x) => ({ model: x.model, field: s(x.field), unit: s(x.unit) })),
    site: s(p.location?.site), room: s(p.location?.room), description: s(p.location?.description),
    latitude: s(p.location?.latitude), longitude: s(p.location?.longitude),
    conn_kind: p.connectivity.kind, network_quality: p.connectivity.network_quality ?? 'unknown',
    network_name: s(p.connectivity.network_name), rssi: s(p.connectivity.expected_rssi_dbm),
    power_source: p.power?.source ?? 'other', battery_mah: s(p.power?.battery_capacity_mah), has_backup: !!p.power?.has_backup,
    period_s: p.sampling?.period_ms ? String(p.sampling.period_ms / 1000) : '', clock_source: p.sampling?.clock_source ?? 'NONE',
    notes: s(p.notes),
  }
}

export const CONN_LABEL: Record<string, string> = { wifi: 'Wi-Fi', ethernet: 'Ethernet', cellular: 'Celular', lora: 'LoRa', nbiot: 'NB-IoT', other: 'Otra' }
export const QUALITY_LABEL: Record<string, string> = { stable: 'Estable', intermittent: 'Con cortes', unknown: 'No se sabe' }
export const POWER_LABEL: Record<string, string> = { mains: 'Red eléctrica', usb: 'USB', battery: 'Batería', solar: 'Solar', poe: 'PoE', other: 'Otra' }
export const CLOCK_LABEL: Record<string, string> = {
  NTP: 'NTP (sincronizado por red)', GPS: 'GPS', RTC: 'RTC local sin sincronizar', ESTIMATED: 'Estimado desde la última sincronización', NONE: 'Sin reloj (solo uptime)',
}
