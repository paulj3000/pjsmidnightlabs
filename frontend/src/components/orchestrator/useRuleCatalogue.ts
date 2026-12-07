import { useEffect, useState } from 'react';
import { useApi } from '../../services/ApiContext';
import type { RuleCatalogue } from '../../types/orchestrator';
import { RULE_ACTIONS, RULE_TRIGGERS, type CatalogueParameter } from './constants';

export interface RuleCatalogueView {
  triggers: Record<string, { label: string; conditions: readonly string[] }>;
  actions: Record<
    string,
    {
      label: string;
      automatic: boolean;
      triggers: readonly string[];
      parameters: Record<string, CatalogueParameter>;
    }
  >;
  /** `api`: GET /v1/rules/catalogue; `fallback`: the bundled copy, used only when the request fails. */
  source: 'api' | 'fallback';
}

export const FALLBACK_RULE_CATALOGUE: RuleCatalogueView = {
  triggers: RULE_TRIGGERS,
  actions: RULE_ACTIONS,
  source: 'fallback',
};

const isStringList = (v: unknown): v is string[] => Array.isArray(v) && v.every((x) => typeof x === 'string');

/** Converts the backend catalogue to the editor's lookup tables; `null` when the payload is malformed. */
export function catalogueView(raw: RuleCatalogue | null | undefined): RuleCatalogueView | null {
  if (!raw || !Array.isArray(raw.triggers) || !Array.isArray(raw.actions)) return null;
  const triggers: RuleCatalogueView['triggers'] = {};
  for (const t of raw.triggers) {
    if (!t || typeof t.trigger !== 'string' || typeof t.label !== 'string' || !isStringList(t.conditions)) {
      return null;
    }
    triggers[t.trigger] = { label: t.label, conditions: t.conditions };
  }
  const actions: RuleCatalogueView['actions'] = {};
  for (const a of raw.actions) {
    if (
      !a ||
      typeof a.action !== 'string' ||
      typeof a.label !== 'string' ||
      !isStringList(a.triggers) ||
      typeof a.parameters !== 'object' ||
      a.parameters === null
    ) {
      return null;
    }
    const parameters: Record<string, CatalogueParameter> = {};
    for (const [key, p] of Object.entries(a.parameters)) {
      if (!p || (p.type !== 'choice' && p.type !== 'text')) return null;
      if (p.values !== undefined && !isStringList(p.values)) return null;
      parameters[key] = p;
    }
    actions[a.action] = {
      label: a.label,
      automatic: a.automatic_allowed === true,
      triggers: a.triggers,
      parameters,
    };
  }
  if (Object.keys(triggers).length === 0 || Object.keys(actions).length === 0) return null;
  return { triggers, actions, source: 'api' };
}

/**
 * The rule catalogue from GET /v1/rules/catalogue. `null` while loading; the bundled copy (constants.ts) is
 * used only when the request fails or returns something unusable.
 */
export function useRuleCatalogue(): RuleCatalogueView | null {
  const api = useApi();
  const [catalogue, setCatalogue] = useState<RuleCatalogueView | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    api.orchestrator
      .getRuleCatalogue(controller.signal)
      .then((raw) => {
        if (!controller.signal.aborted) setCatalogue(catalogueView(raw) ?? FALLBACK_RULE_CATALOGUE);
      })
      .catch(() => {
        if (!controller.signal.aborted) setCatalogue(FALLBACK_RULE_CATALOGUE);
      });
    return () => controller.abort();
  }, [api]);
  return catalogue;
}
