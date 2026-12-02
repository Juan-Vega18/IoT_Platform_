// Dónde está la API real y si este despliegue es una demostración.
export const API_BASE_URL: string = import.meta.env.VITE_API_BASE_URL ?? '/api/v1'

/** Solo en despliegues de demostración: avisa de que los nodos son simulados. */
export const DEMO_NOTICE: string = import.meta.env.VITE_DEMO_NOTICE ?? ''
/** Solo en la demo: credenciales públicas de la cuenta de ejemplo, "correo contraseña". */
export const DEMO_LOGIN: string = import.meta.env.VITE_DEMO_LOGIN ?? ''
