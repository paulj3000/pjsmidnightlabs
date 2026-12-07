import type { JsonValue } from '../types/api';

const DATE_STYLE_KEY = 'pml-date-style';
let defaultDateStyle: 'locale' | 'iso' =
  typeof localStorage !== 'undefined' && localStorage.getItem(DATE_STYLE_KEY) === 'iso' ? 'iso' : 'locale';

/** Persist the user's preferred date style (Account Settings). */
export function setDateStyle(style: 'locale' | 'iso') {
  defaultDateStyle = style;
  try {
    localStorage.setItem(DATE_STYLE_KEY, style);
  } catch {
    /* storage unavailable */
  }
}

export function formatDateTime(
  value: string | null | undefined,
  style: 'locale' | 'iso' = defaultDateStyle,
): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  if (style === 'iso') return date.toISOString();
  return date.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

export function relativeTime(value: string | null | undefined, now: number = Date.now()): string {
  if (!value) return 'never';
  const then = new Date(value).getTime();
  if (Number.isNaN(then)) return '—';
  const seconds = Math.round((now - then) / 1000);
  if (seconds < 0) return 'just now';
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}

/** "symbols_analyzed" -> "Symbols analyzed", "ticketID" -> "Ticket ID" */
export function labelize(key: string): string {
  const spaced = key
    .replace(/[_-]+/g, ' ')
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/\s+/g, ' ')
    .trim();
  if (!spaced) return key;
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

export function formatScalar(value: JsonValue): string {
  if (value === null) return 'null';
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  if (typeof value === 'number') return Number.isInteger(value) ? value.toLocaleString() : String(value);
  return String(value);
}

export function isContainer(value: JsonValue): value is JsonValue[] | { [key: string]: JsonValue } {
  return value !== null && typeof value === 'object';
}

export function formatCount(value: number, capped = false): string {
  return `${value.toLocaleString()}${capped ? '+' : ''}`;
}

/** Local midnight as ISO string (used for "messages today" in the viewer's time zone). */
export function startOfLocalDay(now: Date = new Date()): string {
  const d = new Date(now);
  d.setHours(0, 0, 0, 0);
  return d.toISOString();
}

/** Convert a <input type="datetime-local"> value to ISO (UTC). */
export function localInputToIso(value: string): string | undefined {
  if (!value) return undefined;
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString();
}
