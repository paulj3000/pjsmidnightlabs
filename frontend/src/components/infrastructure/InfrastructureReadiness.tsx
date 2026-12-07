/**
 * v0.5.2 operator-only infrastructure section of the readiness page: stack resource capacity, API route
 * capacity, queue health, AI infrastructure configuration and deployment status. The backend sends it only
 * to members of the `platform-operators` group; for everyone else this renders nothing.
 */
import type { ServiceConfig } from '../../config/services';
import type { CapacityStatus, InfrastructureReadiness, ReadinessStatus } from '../../types/readiness';

const CAPACITY: Record<CapacityStatus, { label: string; tone: string; bar: string }> = {
  ok: { label: 'Below warn', tone: 'badge-info', bar: 'bg-accent' },
  warn: { label: 'Warn', tone: 'badge-warn', bar: 'bg-warn' },
  high: { label: 'High', tone: 'badge-warn', bar: 'bg-warn' },
  block: { label: 'Growth blocked', tone: 'badge-bad', bar: 'bg-bad' },
  baseline_exception: { label: 'Baseline exception', tone: 'badge-warn', bar: 'bg-warn' },
  unverified: { label: 'Unverified', tone: 'badge-outline-muted', bar: 'bg-muted' },
};

const STATUS_LABEL: Record<ReadinessStatus, string> = {
  healthy: 'Healthy',
  configured: 'Configured',
  not_configured: 'Not configured',
  unverified: 'Unverified',
  degraded: 'Degraded',
  failed: 'Failed',
  unsupported: 'Unsupported',
};

function CapacityBadge({ status }: { status: CapacityStatus }) {
  const meta = CAPACITY[status] ?? CAPACITY.unverified;
  return (
    <span className={`badge ${meta.tone}`} data-testid="capacity-status">
      {meta.label}
    </span>
  );
}

function CapacityBar({
  label,
  percent,
  status,
}: {
  label: string;
  percent: number | null;
  status: CapacityStatus;
}) {
  if (percent == null) return <span className="text-muted">No data</span>;
  const value = Math.max(0, Math.min(100, Math.round(percent)));
  const meta = CAPACITY[status] ?? CAPACITY.unverified;
  return (
    <div className="flex items-center gap-2 text-[0.85rem]">
      <div
        className="h-2 min-w-24 flex-1 overflow-hidden rounded-full bg-line"
        role="progressbar"
        aria-label={`${label} capacity used`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={value}
        aria-valuetext={`${value}%`}
      >
        <div className={`h-full ${meta.bar}`} style={{ width: `${value}%` }} />
      </div>
      <span className="w-12 flex-none text-right tabular-nums">{value}%</span>
    </div>
  );
}

function flag(value: boolean | null | undefined, yes = 'Yes', no = 'No') {
  return value == null ? 'Unknown' : value ? yes : no;
}

export function InfrastructureReadinessSection({
  infrastructure,
  services,
}: {
  infrastructure: InfrastructureReadiness | null | undefined;
  services: Pick<ServiceConfig, 'aiApiUrl'>;
}) {
  if (infrastructure === undefined) return null;
  if (infrastructure === null) {
    return (
      <section className="card mt-5" aria-labelledby="infra-heading" data-testid="infrastructure-section">
        <h2 id="infra-heading" className="text-[1.05rem]">
          Infrastructure (platform operators)
        </h2>
        <p className="m-0 text-muted">Infrastructure details could not be loaded right now.</p>
      </section>
    );
  }
  const { capacity, ai, queues, deployment } = infrastructure;
  return (
    <section className="card mt-5" aria-labelledby="infra-heading" data-testid="infrastructure-section">
      <h2 id="infra-heading" className="text-[1.05rem]">
        Infrastructure (platform operators)
      </h2>
      {capacity.source === 'synthesized' ? (
        <p className="notice notice-warning" role="note" data-testid="capacity-source">
          {capacity.label ?? 'Synthesized estimate — not measured from AWS'}
          {capacity.generated_at ? ` (generated ${capacity.generated_at}` : ''}
          {capacity.generated_at && capacity.git_sha
            ? `, ${capacity.git_sha})`
            : capacity.generated_at
              ? ')'
              : ''}
          .
          {capacity.thresholds
            ? ` Thresholds: warn ${capacity.thresholds.warn}%, high ${capacity.thresholds.high}%, block growth ${capacity.thresholds.block}%.`
            : ''}
        </p>
      ) : (
        <p className="notice" role="note" data-testid="capacity-source">
          No capacity report is available; capacity is unverified.
        </p>
      )}
      {capacity.warnings.length > 0 && (
        <ul className="mb-3" aria-label="Capacity warnings" data-testid="capacity-warnings">
          {capacity.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
      {capacity.stacks.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full" aria-label="Stack resource capacity">
            <thead>
              <tr>
                <th scope="col">Stack</th>
                <th scope="col">Resources</th>
                <th scope="col">Used</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {capacity.stacks.map((s) => (
                <tr key={s.name} data-testid="stack-capacity">
                  <th scope="row" className="text-left font-medium">
                    {s.name}
                  </th>
                  <td className="tabular-nums">
                    {s.resources ?? '—'} / {s.limit ?? '—'}
                  </td>
                  <td>
                    <CapacityBar label={`Stack ${s.name}`} percent={s.percent} status={s.status} />
                  </td>
                  <td>
                    <CapacityBadge status={s.status} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {capacity.apis.length > 0 && (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full" aria-label="API route capacity">
            <thead>
              <tr>
                <th scope="col">API</th>
                <th scope="col">Routes</th>
                <th scope="col">Integrations / authorizers</th>
                <th scope="col">Used</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {capacity.apis.map((a) => (
                <tr key={`${a.stack ?? ''}/${a.name}`} data-testid="api-capacity">
                  <th scope="row" className="text-left font-medium">
                    {a.name}
                    {a.stack ? <span className="text-muted"> ({a.stack})</span> : null}
                  </th>
                  <td className="tabular-nums">
                    {a.routes ?? '—'} / {a.route_limit ?? '—'}
                    {a.limit_adjustable ? <span className="text-muted"> (adjustable quota)</span> : null}
                  </td>
                  <td className="tabular-nums">
                    {a.integrations ?? '—'} / {a.authorizers ?? '—'}
                  </td>
                  <td>
                    <CapacityBar label={`API ${a.name}`} percent={a.percent} status={a.status} />
                  </td>
                  <td>
                    <CapacityBadge status={a.status} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <dl className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-2" data-testid="infrastructure-config">
        <div>
          <dt className="font-semibold">Queues and dead-letter queues</dt>
          <dd className="m-0">
            {STATUS_LABEL[queues.status] ?? 'Unverified'} — {queues.detail}
          </dd>
        </div>
        <div>
          <dt className="font-semibold">Deployment status</dt>
          <dd className="m-0">
            {STATUS_LABEL[deployment.status] ?? 'Unverified'} — {deployment.detail}
          </dd>
        </div>
        <div data-testid="ai-infrastructure">
          <dt className="font-semibold">AI infrastructure</dt>
          <dd className="m-0">
            AI API URL on this site: {services.aiApiUrl ? 'configured' : 'not configured'}. AI enabled:{' '}
            {flag(ai.ai_enabled)}. Bedrock permitted: {flag(ai.bedrock_enabled)}. Providers configured:{' '}
            {ai.providers_configured}. Paid calls: {ai.paid_calls}.
          </dd>
        </div>
      </dl>
    </section>
  );
}
