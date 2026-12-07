import { formatCount, formatScalar, labelize, relativeTime } from './format';

describe('format helpers', () => {
  it('labelizes arbitrary keys', () => {
    expect(labelize('symbols_analyzed')).toBe('Symbols analyzed');
    expect(labelize('ticketID')).toBe('Ticket ID');
    expect(labelize('steps')).toBe('Steps');
    expect(labelize('kebab-case-key')).toBe('Kebab case key');
  });

  it('formats scalars without coercing to HTML', () => {
    expect(formatScalar(null)).toBe('null');
    expect(formatScalar(true)).toBe('true');
    expect(formatScalar(1.5)).toBe('1.5');
    expect(formatScalar('<b>x</b>')).toBe('<b>x</b>');
  });

  it('computes relative time', () => {
    const now = Date.parse('2026-01-01T12:00:00Z');
    expect(relativeTime('2026-01-01T11:59:30Z', now)).toBe('30s ago');
    expect(relativeTime('2026-01-01T11:00:00Z', now)).toBe('1h ago');
    expect(relativeTime('2025-12-25T12:00:00Z', now)).toBe('7d ago');
    expect(relativeTime(null, now)).toBe('never');
  });

  it('formats capped counts', () => {
    expect(formatCount(1000, true)).toMatch(/\+$/);
  });
});
