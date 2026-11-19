/* eslint-disable security/detect-unsafe-regex */
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

/**
 * Módulo de Utilidades de Seguridad para Vue 3 (RoSGrid)
 * Proporciona defensas en profundidad contra XSS, inyección de URLs maliciosas
 * y Prototype Pollution en el frontend.
 */

const ALLOWED_PROTOCOLS = new Set(['http:', 'https:', 'mailto:', 'tel:']);
const DANGEROUS_PROTOCOLS_REGEX = /^(javascript|data|vbscript|file):/i;

/**
 * Valida si una URL es segura para ser enlazada en atributos :href o :src.
 * Rechaza esquemas ejecutables como javascript: o data:
 */
export function isSafeUrl(url: string | null | undefined): boolean {
  if (!url || typeof url !== 'string') {
    return false;
  }

  const trimmed = url.trim();
  if (trimmed === '' || DANGEROUS_PROTOCOLS_REGEX.test(trimmed)) {
    return false;
  }

  // Rutas relativas seguras (ej. /inventory, #main-content)
  if (trimmed.startsWith('/') || trimmed.startsWith('#')) {
    return !trimmed.startsWith('//'); // Evitar Protocol-Relative URLs externas si no están autorizadas
  }

  try {
    const parsed = new URL(trimmed);
    return ALLOWED_PROTOCOLS.has(parsed.protocol);
  } catch {
    return false;
  }
}

/**
 * Sanitiza una URL devolviendo un fallback seguro si no pasa la validación.
 */
export function sanitizeUrl(url: string | null | undefined, fallback = '#'): string {
  if (isSafeUrl(url)) {
    return (url as string).trim();
  }
  return fallback;
}

const FORBIDDEN_KEYS = new Set(['__proto__', 'constructor', 'prototype']);

/**
 * Sanitiza recursivamente un objeto o diccionario eliminando llaves peligrosas
 * que causan Prototype Pollution (__proto__, constructor, prototype).
 */
export function sanitizeObject<T>(input: T): T {
  if (input === null || typeof input !== 'object') {
    return input;
  }

  if (Array.isArray(input)) {
    return input.map((item) => sanitizeObject(item)) as unknown as T;
  }

  const result = Object.create(null) as Record<string, unknown>;
  const source = input as Record<string, unknown>;

  for (const [key, value] of Object.entries(source)) {
    if (!FORBIDDEN_KEYS.has(key)) {
      // eslint-disable-next-line security/detect-object-injection
      result[key] = sanitizeObject(value);
    }
  }

  return result as T;
}

/**
 * Crea un diccionario de datos puro con prototipo nulo (Object.create(null)),
 * completamente inmune a ataques de contaminación de prototipo.
 */
export function createSafeRecord<V = unknown>(): Record<string, V> {
  return Object.create(null) as Record<string, V>;
}

/**
 * Sanitiza y escapa caracteres especiales HTML para prevenir Cross-Site Scripting (XSS)
 * en inyecciones directas de DOM (ej. Popups de Leaflet o tooltips).
 */
export function escapeHtml(value: unknown): string {
  if (value === null || value === undefined) {
    return '';
  }
  let str: string;
  if (typeof value === 'string') {
    str = value;
  } else if (typeof value === 'number' || typeof value === 'boolean' || typeof value === 'bigint') {
    str = String(value);
  } else if (typeof value === 'object') {
    const hasCustomToString =
      'toString' in value &&
      typeof value.toString === 'function' &&
      value.toString !== Object.prototype.toString;
    str = hasCustomToString
      ? (value as { toString: () => string }).toString()
      : (JSON.stringify(value) ?? '');
  } else {
    str = '';
  }

  return str
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

/**
 * Purga etiquetas peligrosas (<script>, <iframe>, <object>, <embed>, <svg>, <math>)
 * y manejadores de eventos inline (on*= incluso tras /) de fragmentos HTML controlados
 * (ej. plantillas de popups cartográficos cuyos valores interpolados ya fueron escapados mediante escapeHtml).
 */
export function sanitizeHtml(htmlFragment: string): string {
  if (!htmlFragment || typeof htmlFragment !== 'string') {
    return '';
  }
  let current = htmlFragment;
  for (let i = 0; i < 10; i++) {
    const next = current
      .replaceAll(/<(script|iframe|object|embed|svg|math)\b[\s\S]*?<\/\1\s*>/gi, '')
      .replaceAll(/<\/?(?:script|iframe|object|embed|svg|math)\b[^>]*>/gi, '')
      .replaceAll(/(?:\s+|\/+)on[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, '')
      .replaceAll(/(?:javascript|vbscript)\s*:/gi, '');
    if (next === current) {
      break;
    }
    current = next;
  }
  return current;
}
