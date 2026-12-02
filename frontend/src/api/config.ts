// Dónde está la API y si se usa el mock. Todo lo que hay que tocar para conectar la API real.
export const API_MOCK = (import.meta.env.VITE_API_MOCK ?? 'true') !== 'false'
export const API_BASE_URL: string = import.meta.env.VITE_API_BASE_URL ?? '/api/v1'
