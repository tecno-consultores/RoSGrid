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

const ALLOWED_HTML_TAGS = new Set([
  'a',
  'b',
  'br',
  'button',
  'code',
  'div',
  'em',
  'i',
  'li',
  'ol',
  'p',
  'pre',
  'span',
  'strong',
  'ul',
]);
const BLOCKED_HTML_SUBTREES = new Set([
  'script',
  'style',
  'iframe',
  'object',
  'embed',
  'svg',
  'math',
  'form',
  'meta',
  'base',
]);
const SAFE_BG_COLOR_STYLE_RE =
  /^background-color:\s*(?:#[0-9a-fA-F]{3,8}|rgb\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*\)|[a-zA-Z]{3,20})\s*;?$/;

function isSafeHttpUrl(rawHref: string): boolean {
  const trimmed = rawHref.trim();
  if (!trimmed) return false;
  if (trimmed.startsWith('/')) return !trimmed.startsWith('//');
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === 'https:' || parsed.protocol === 'http:';
  } catch {
    return false;
  }
}

const SIMPLE_SAFE_ATTRS = new Set(['class', 'title', 'data-router-id']);
const ALLOWED_BUTTON_TYPES = new Set(['button', 'submit', 'reset']);

function copySafeAttribute(tag: string, attr: Attr, cleanEl: Element): void {
  const name = attr.name.toLowerCase();
  const val = attr.value;
  if (name.startsWith('on')) return;
  if (SIMPLE_SAFE_ATTRS.has(name)) {
    cleanEl.setAttribute(name, val);
    return;
  }
  if (tag === 'button' && name === 'type' && ALLOWED_BUTTON_TYPES.has(val)) {
    cleanEl.setAttribute('type', val);
    return;
  }
  if (tag === 'a' && name === 'href' && isSafeHttpUrl(val)) {
    cleanEl.setAttribute('href', val.trim());
    cleanEl.setAttribute('rel', 'noopener noreferrer');
    return;
  }
  if (tag === 'span' && name === 'style' && SAFE_BG_COLOR_STYLE_RE.test(val.trim())) {
    cleanEl.setAttribute('style', val.trim());
  }
}

function appendSanitizedChildren(source: Node, target: Node, outDoc: Document): void {
  for (const child of Array.from(source.childNodes)) {
    const cleanChild = sanitizeDomNode(child, outDoc);
    if (cleanChild) target.appendChild(cleanChild);
  }
}

function sanitizeDomNode(node: Node, outDoc: Document): Node | null {
  if (node.nodeType === 3) {
    return outDoc.createTextNode(node.nodeValue || '');
  }
  if (node.nodeType !== 1) {
    return null;
  }
  const el = node as Element;
  const tag = el.tagName.toLowerCase();
  if (BLOCKED_HTML_SUBTREES.has(tag)) {
    return null;
  }
  if (!ALLOWED_HTML_TAGS.has(tag)) {
    const frag = outDoc.createDocumentFragment();
    appendSanitizedChildren(el, frag, outDoc);
    return frag;
  }

  const cleanEl = outDoc.createElement(tag);
  for (const attr of Array.from(el.attributes)) {
    copySafeAttribute(tag, attr, cleanEl);
  }
  appendSanitizedChildren(el, cleanEl, outDoc);
  return cleanEl;
}

/**
 * Sanitiza fragmentos HTML mediante parseo DOM real (DOMParser) y lista blanca
 * estricta de etiquetas y atributos seguros, con fallback escapeHtml sin DOM.
 */
export function sanitizeHtml(htmlFragment: string): string {
  if (!htmlFragment || typeof htmlFragment !== 'string') {
    return '';
  }
  if (typeof DOMParser === 'undefined' || typeof document === 'undefined') {
    return escapeHtml(htmlFragment);
  }
  const parsed = new DOMParser().parseFromString(htmlFragment, 'text/html');
  const container = parsed.createElement('div');
  for (const child of Array.from(parsed.body.childNodes)) {
    const cleanChild = sanitizeDomNode(child, parsed);
    if (cleanChild) container.appendChild(cleanChild);
  }
  return container.innerHTML;
}
