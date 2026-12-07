/**
 * Budget presentation helpers (v0.5.1). Estimates are always marked as estimates ("≈ … (estimated)") and
 * never formatted like an exact, provider-reported amount.
 */
import type { CostKind } from '../types/budgets';
import type { OrchestratorTone } from './orchestratorLabels';

export const COST_KIND_LABELS: Record<CostKind, string> = {
  provider_reported: 'Provider reported',
  estimated: 'Estimated',
  subscription: 'Subscription (no per-job cost)',
  unknown: 'Unknown',
};

export const COST_KIND_TONES: Record<CostKind, OrchestratorTone> = {
  provider_reported: 'good',
  estimated: 'warn',
  subscription: 'neutral',
  unknown: 'neutral',
};

export function costKindLabel(kind: string | null | undefined): string {
  if (!kind) return 'Unknown';
  return COST_KIND_LABELS[kind as CostKind] ?? kind;
}

const USD = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  minimumFractionDigits: 2,
  maximumFractionDigits: 4,
});

/** A provider-reported (or configured) amount, e.g. "$1.25". `null` → "—". */
export function formatUsd(value: number | null | undefined): string {
  if (value == null || Number.isNaN(value)) return '—';
  return USD.format(value);
}

/** An estimated amount: always approximate and labelled, e.g. "≈ $1.00 (estimated)". */
export function formatEstimatedUsd(value: number | null | undefined): string {
  if (value == null || Number.isNaN(value)) return '—';
  return `≈ ${USD.format(value)} (estimated)`;
}

/** Amount for a cost kind: only provider-reported amounts are shown without the estimate marker. */
export function formatCost(value: number | null | undefined, kind: string | null | undefined): string {
  if (kind === 'provider_reported') return formatUsd(value);
  if (kind === 'subscription') return value ? formatEstimatedUsd(value) : 'Included in subscription';
  return formatEstimatedUsd(value);
}

/** Limit text: `null` = no limit. */
export function formatLimit(value: number | null | undefined): string {
  return value == null ? 'No limit' : formatUsd(value);
}

export function budgetTone(percent: number | null | undefined, exhausted: boolean): OrchestratorTone {
  if (exhausted) return 'bad';
  if (percent == null) return 'neutral';
  if (percent >= 80) return 'warn';
  return 'good';
}

/** Parse a money input: '' → null (no limit), otherwise a non-negative number or an error message. */
export function parseMoney(raw: string, label: string): number | null | string {
  const text = raw.trim();
  if (text === '') return null;
  const value = Number(text);
  if (!Number.isFinite(value) || value < 0) return `${label} must be a non-negative amount or empty.`;
  return Math.round(value * 1_000_000) / 1_000_000;
}

/** Parse "50, 80, 100" → [50, 80, 100] or an error message. */
export function parseThresholds(raw: string): number[] | string {
  const parts = raw
    .split(/[\s,]+/)
    .map((p) => p.trim())
    .filter(Boolean);
  const values = parts.map(Number);
  if (
    values.length < 1 ||
    values.length > 5 ||
    values.some((v) => !Number.isInteger(v) || v < 1 || v > 100)
  ) {
    return 'Warning thresholds must be 1 to 5 whole percentages between 1 and 100.';
  }
  return [...new Set(values)].sort((a, b) => a - b);
}

export function formatSeconds(value: number | null | undefined): string {
  if (value == null) return 'No limit';
  if (value % 3600 === 0) return `${value / 3600} h`;
  if (value % 60 === 0) return `${value / 60} min`;
  return `${value} s`;
}
