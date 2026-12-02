import type { Classification, HealthStatus, RejectionCode, Severity, TimeQuality } from '../api/types'

/** true si `code` es una clave de `table`. Para campos que la API declara como texto libre. */
export function known<K extends string>(table: Record<K, unknown>, code: string | null | undefined): code is K {
  return code != null && Object.prototype.hasOwnProperty.call(table, code)
}

export const healthLabel: Record<HealthStatus, string> = {
  receiving: 'Recibiendo',
  late: 'Atrasado',
  silent: 'En silencio',
  never: 'Sin datos',
  retired: 'De baja',
}

export const classificationLabel: Record<Classification, string> = {
  NEW: 'Nueva',
  GAP: 'Tras hueco',
  OUT_OF_ORDER: 'Fuera de orden',
  DUPLICATED: 'Duplicada',
  IDENTITY_CONFLICT: 'Conflicto de identidad',
}

export const classificationHelp: Record<Classification, string> = {
  NEW: 'Identidad nueva, secuencia siguiente a la última del arranque.',
  GAP: 'Identidad nueva que deja secuencias sin recibir antes de ella.',
  OUT_OF_ORDER: 'Identidad nueva menor que la última recibida: rellena un hueco (típico de BACKLOG).',
  DUPLICATED: 'La identidad ya existía con la misma huella: reenvío, no dato nuevo.',
  IDENTITY_CONFLICT: 'La identidad ya existía con otra huella: mismo (nodo, arranque, secuencia) y contenido distinto. La canónica no se toca.',
}

export const timeQualityLabel: Record<TimeQuality, string> = {
  SYNCED: 'Sincronizado',
  UNSYNCED: 'Estimado',
  NO_DEVICE_TIME: 'Sin hora',
}

export const severityLabel: Record<Severity, string> = {
  INFO: 'Info',
  WARNING: 'Aviso',
  CRITICAL: 'Crítico',
}

export const eventLabel: Record<string, string> = {
  SEQUENCE_GAP_DETECTED: 'Hueco de secuencia detectado',
  OUT_OF_ORDER_RECEIVED: 'Llegada fuera de orden',
  DUPLICATE_RECEIVED: 'Duplicado recibido',
  IDENTITY_CONFLICT: 'Conflicto de identidad',
  BOOT_REGRESSION: 'Regresión de arranque',
  MESSAGE_REJECTED: 'Mensaje rechazado',
  WORKER_CONNECTED: 'Receptor conectado',
  WORKER_DISCONNECTED: 'Receptor desconectado',
  NODE_REGISTERED: 'Nodo registrado',
  NODE_RETIRED: 'Nodo dado de baja',
  DEVICE_TYPE_PUBLISHED: 'Tipo de dispositivo publicado',
  REVALIDATED: 'Revalidado',
  DEVICE_TYPE_VERSION_PUBLISHED: 'Versión de tipo publicada',
  MQTT_CREDENTIAL_ISSUED: 'Credencial MQTT emitida',
  MQTT_CREDENTIAL_REVOKED: 'Credencial MQTT revocada',
  NODE_UPDATED: 'Nodo modificado',
  TENANT_CREATED: 'Tenant creado',
  TENANT_UPDATED: 'Tenant modificado',
  MEMBER_ADDED: 'Miembro añadido',
  MEMBER_REMOVED: 'Miembro retirado',
  USER_CREATED: 'Usuario creado',
  USER_UPDATED: 'Usuario modificado',
  LOGIN_SUCCEEDED: 'Inicio de sesión',
  LOGIN_FAILED: 'Inicio de sesión fallido',
  LOGIN_THROTTLED: 'Inicio de sesión bloqueado',
  LOGOUT: 'Cierre de sesión',
  PASSWORD_CHANGED: 'Contraseña cambiada',
  REFRESH_TOKEN_REUSE: 'Reutilización de token de renovación',
  PLATFORM_ADMIN_BOOTSTRAPPED: 'Administrador de plataforma creado',
}

export const rejectionHelp: Record<RejectionCode, string> = {
  PAYLOAD_TOO_LARGE: 'El mensaje supera 16 KiB.',
  INVALID_UTF8: 'Los bytes no son UTF-8 válido.',
  INVALID_JSON: 'No es JSON válido.',
  DUPLICATE_KEYS: 'El JSON repite una clave en el mismo objeto.',
  ENVELOPE_INVALID: 'El sobre no cumple el contrato v1.',
  UNSUPPORTED_SCHEMA_VERSION: 'Versión de esquema no soportada.',
  TOPIC_INVALID: 'El topic no sigue iot/v1/{tenant}/{node}/telemetry.',
  TOPIC_NODE_MISMATCH: 'El nodo del topic no coincide con node.id.',
  TOPIC_TENANT_MISMATCH: 'El tenant del topic no es el del nodo.',
  UNKNOWN_NODE: 'El nodo no está registrado.',
  NODE_RETIRED: 'El nodo está dado de baja.',
  DEVICE_TYPE_MISMATCH: 'El tipo de dispositivo no es el registrado para el nodo.',
  DATA_SCHEMA_INVALID: 'data no cumple el esquema de su tipo.',
  TIME_INCONSISTENT: 'Los campos de tiempo se contradicen.',
}
