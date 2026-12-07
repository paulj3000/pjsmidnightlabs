/** Compact capability summary of one provider on a host (installed, auth, execution, cost/usage support). */
import {
  COST_ENFORCEMENT_LABELS,
  USAGE_REPORTING_LABELS,
  type ProviderCapabilities as Caps,
} from '../../types/providerCapabilities';

export function ProviderCapabilities({ capabilities }: { capabilities?: Caps | null }) {
  if (!capabilities) return null;
  const items: string[] = [];
  if (capabilities.installed != null) items.push(capabilities.installed ? 'Installed' : 'Not installed');
  if (capabilities.execution_available != null) {
    items.push(capabilities.execution_available ? 'Execution available' : 'Execution unavailable');
  }
  if (capabilities.cost_enforcement) items.push(COST_ENFORCEMENT_LABELS[capabilities.cost_enforcement]);
  if (capabilities.usage_reporting) {
    items.push(
      USAGE_REPORTING_LABELS[capabilities.usage_reporting] +
        (capabilities.live_usage ? ' while running' : ''),
    );
  }
  if (capabilities.cancellation === 'process_group') items.push('Cancellable');
  if (capabilities.resource_isolation === 'provider_sandbox') items.push('Provider sandbox');
  return (
    <span
      className="flex flex-wrap items-center gap-1 text-[0.82rem] text-muted"
      data-testid="provider-capabilities"
    >
      {capabilities.verified === false && <span className="badge badge-warn">Unverified adapter</span>}
      {items.join(' · ')}
    </span>
  );
}
