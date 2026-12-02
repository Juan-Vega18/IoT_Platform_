// Dibujos de línea de cada plataforma: identifican la placa de un vistazo sin fotos de stock.
// Trazo en currentColor; el chip/SoC en el azul frío (lo que escribe un instrumento).
import type { Platform } from '../api/onboarding'

export const PLATFORMS: { id: Platform; label: string; hint: string }[] = [
  { id: 'esp32', label: 'ESP32', hint: 'Wi-Fi y Bluetooth, doble núcleo' },
  { id: 'esp8266', label: 'ESP8266', hint: 'Wi-Fi, NodeMCU o Wemos D1' },
  { id: 'raspberry-pi', label: 'Raspberry Pi', hint: 'Linux, Python' },
  { id: 'arduino', label: 'Arduino', hint: 'Uno R4 WiFi, Nano 33 IoT, MKR' },
  { id: 'stm32', label: 'STM32', hint: 'Nucleo, Blue Pill, con módem' },
  { id: 'rp2040', label: 'Pico W', hint: 'RP2040 con Wi-Fi, MicroPython' },
  { id: 'other', label: 'Otro', hint: 'Cualquier equipo que hable MQTT' },
]

export function platformLabel(p: string | undefined | null): string {
  if (p === 'simulated') return 'Simulado'
  return PLATFORMS.find((x) => x.id === p)?.label ?? 'Sin ficha'
}

const S = { fill: 'none', stroke: 'currentColor', strokeWidth: 1.4, strokeLinejoin: 'round' as const, strokeLinecap: 'round' as const }
const C = { ...S, stroke: 'var(--color-cool)' }

function pins(x: number, y: number, n: number, dx: number, vertical = false) {
  return Array.from({ length: n }, (_, i) =>
    vertical ? <circle key={i} cx={x} cy={y + i * dx} r={1.1} fill="currentColor" stroke="none" /> : <circle key={i} cx={x + i * dx} cy={y} r={1.1} fill="currentColor" stroke="none" />,
  )
}

export function DeviceArt({ platform, size = 96 }: { platform: string; size?: number }) {
  const body = (() => {
    switch (platform) {
      case 'esp32':
        return (
          <>
            <rect x="34" y="10" width="52" height="60" rx="3" {...S} />
            {pins(38, 14, 15, 3.6, true)}
            {pins(82, 14, 15, 3.6, true)}
            <rect x="44" y="16" width="32" height="26" rx="1.5" {...C} />
            <path d="M48 20h24M48 24h6v4h6v-4h6v4h6" {...C} />
            <rect x="52" y="60" width="16" height="7" rx="1.5" {...S} />
            <circle cx="46" cy="52" r="2.4" {...S} />
            <circle cx="74" cy="52" r="2.4" {...S} />
          </>
        )
      case 'esp8266':
        return (
          <>
            <rect x="30" y="16" width="60" height="50" rx="3" {...S} />
            {pins(36, 20, 15, 3.1, true)}
            {pins(84, 20, 15, 3.1, true)}
            <rect x="44" y="22" width="32" height="22" rx="1.5" {...C} />
            <path d="M48 26h20l-4 4h4l-4 4" {...C} />
            <rect x="53" y="58" width="14" height="6" rx="1.5" {...S} />
          </>
        )
      case 'raspberry-pi':
        return (
          <>
            <rect x="14" y="14" width="92" height="56" rx="4" {...S} />
            {pins(24, 19, 20, 3.6)}
            {pins(24, 23, 20, 3.6)}
            <rect x="40" y="34" width="20" height="20" rx="1.5" {...C} />
            <rect x="68" y="36" width="14" height="12" rx="1" {...S} />
            <rect x="94" y="30" width="14" height="12" rx="1" {...S} />
            <rect x="94" y="48" width="14" height="12" rx="1" {...S} />
            <circle cx="20" cy="64" r="2.2" {...S} />
            <circle cx="100" cy="20" r="2.2" {...S} />
          </>
        )
      case 'arduino':
        return (
          <>
            <path d="M16 16h80l8 8v38l-6 6H16z" {...S} />
            {pins(40, 21, 14, 4)}
            {pins(48, 63, 12, 4)}
            <rect x="8" y="26" width="16" height="14" rx="1.5" {...S} />
            <rect x="10" y="48" width="12" height="12" rx="2" {...S} />
            <rect x="56" y="34" width="34" height="14" rx="1.5" {...C} />
            {pins(60, 32, 8, 4)}
            {pins(60, 50, 8, 4)}
          </>
        )
      case 'stm32':
        return (
          <>
            <rect x="22" y="18" width="76" height="46" rx="3" {...S} />
            {pins(28, 23, 17, 4)}
            {pins(28, 59, 17, 4)}
            <rect x="48" y="30" width="22" height="22" rx="1" {...C} transform="rotate(45 59 41)" />
            <circle cx="34" cy="41" r="3" {...S} />
            <rect x="84" y="34" width="10" height="14" rx="1" {...S} />
          </>
        )
      case 'rp2040':
        return (
          <>
            <rect x="38" y="8" width="44" height="64" rx="3" {...S} />
            {pins(42, 13, 16, 3.6, true)}
            {pins(78, 13, 16, 3.6, true)}
            <rect x="50" y="30" width="20" height="20" rx="1.5" {...C} />
            <rect x="52" y="10" width="16" height="10" rx="1" {...S} />
            <rect x="48" y="56" width="24" height="12" rx="1.5" {...S} />
          </>
        )
      case 'simulated':
        return (
          <>
            <rect x="30" y="14" width="60" height="52" rx="4" {...S} strokeDasharray="4 3" />
            <path d="M38 48c6 0 6-16 12-16s6 16 12 16 6-16 12-16 6 16 8 16" {...C} />
            <path d="M40 24h40" {...S} />
          </>
        )
      default:
        return (
          <>
            <rect x="32" y="16" width="56" height="48" rx="4" {...S} />
            <rect x="46" y="28" width="28" height="24" rx="1.5" {...C} />
            {pins(48, 22, 7, 4)}
            {pins(48, 58, 7, 4)}
          </>
        )
    }
  })()
  return (
    <svg className="device-art" viewBox="0 0 120 80" width={size} height={(size * 80) / 120} aria-hidden="true" focusable="false">
      {body}
    </svg>
  )
}
