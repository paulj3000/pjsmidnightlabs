import { Link } from 'react-router';
import { InfraNav } from '../../../components/infrastructure/InfraKit';
import { InfrastructureReadinessSection } from '../../../components/infrastructure/InfrastructureReadiness';
import { PageHeader } from '../../../components/Platform';
import { ErrorState, Loading } from '../../../components/States';
import { getServiceConfig } from '../../../config/services';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type {
  Readiness as ReadinessData,
  ReadinessComponent,
  ReadinessStatus,
} from '../../../types/readiness';
import { formatDateTime } from '../../../utils/format';
import { STACKED_TABLE, useLoader } from '../qa/pageKit';

/** Status label, badge tone and what the status means. "Unverified" is never shown as healthy. */
const READINESS_STATUS: Record<ReadinessStatus, { label: string; tone: string; meaning: string }> = {
  healthy: { label: 'Healthy', tone: 'badge-good', meaning: 'Set up and observed working.' },
  configured: {
    label: 'Configured',
    tone: 'badge-info',
    meaning: 'Set up, but not yet observed working — not the same as healthy.',
  },
  not_configured: {
    label: 'Not configured',
    tone: 'badge-neutral',
    meaning: 'Not set up (may be a safe default).',
  },
  unverified: {
    label: 'Unverified',
    tone: 'badge-outline-muted',
    meaning: 'Could not be checked; treat as unknown, not as healthy.',
  },
  degraded: { label: 'Degraded', tone: 'badge-warn', meaning: 'Set up, but something needs attention.' },
  failed: { label: 'Failed', tone: 'badge-bad', meaning: 'Set up but observed broken.' },
  unsupported: { label: 'Unsupported', tone: 'badge-neutral', meaning: 'This deployment cannot provide it.' },
};

const ORDER: ReadinessStatus[] = [
  'failed',
  'degraded',
  'unverified',
  'not_configured',
  'configured',
  'unsupported',
  'healthy',
];

function ReadinessBadge({ status }: { status: ReadinessStatus }) {
  const meta = READINESS_STATUS[status] ?? READINESS_STATUS.unverified;
  return (
    <span className={`badge ${meta.tone}`} title={meta.meaning} data-testid="readiness-badge">
      {meta.label}
    </span>
  );
}

export default function Readiness() {
  useDocumentTitle('Production readiness');
  const api = useApi();
  const readiness = useLoader((signal) => {
    if (!api.readiness) return Promise.reject(new Error('Readiness is not available.'));
    return api.readiness.getReadiness(signal);
  }, 'readiness');

  return (
    <div className="mx-auto max-w-[1100px]">
      <PageHeader
        title="Production readiness"
        description="Whether this deployment and your account are ready for production use. Only things that were actually observed working are shown as healthy."
        breadcrumb={<Link to="/infrastructure">Infrastructure</Link>}
        actions={
          <button type="button" className="btn btn-secondary" onClick={readiness.reload}>
            Refresh
          </button>
        }
      />
      <InfraNav />
      {readiness.loading && <Loading label="Checking readiness…" />}
      {readiness.error && !readiness.data && (
        <ErrorState title="Could not load readiness" message={errorMessage(readiness.error)} />
      )}
      {readiness.data && <ReadinessView data={readiness.data} />}
    </div>
  );
}

export function ReadinessView({ data }: { data: ReadinessData }) {
  const components = [...data.components].sort(
    (a, b) => ORDER.indexOf(a.status) - ORDER.indexOf(b.status) || a.name.localeCompare(b.name),
  );
  return (
    <>
      <section aria-label="Readiness summary" className="card mb-5">
        <p className="m-0">
          {data.attention_required > 0 ? (
            <strong data-testid="readiness-attention">
              {data.attention_required}{' '}
              {data.attention_required === 1 ? 'component needs' : 'components need'} attention.
            </strong>
          ) : (
            <span data-testid="readiness-attention">No component reports a problem.</span>
          )}{' '}
          <span className="text-muted">Checked {formatDateTime(data.generated_at)}.</span>
        </p>
        <ul className="mt-3 flex list-none flex-wrap gap-2 p-0" aria-label="Status counts">
          {ORDER.filter((s) => (data.summary[s] ?? 0) > 0).map((s) => (
            <li key={s}>
              <ReadinessBadge status={s} /> <span className="text-muted">× {data.summary[s]}</span>
            </li>
          ))}
        </ul>
      </section>
      <div className="overflow-x-auto">
        <table className={STACKED_TABLE} aria-label="Readiness components">
          <thead>
            <tr>
              <th scope="col">Component</th>
              <th scope="col">Status</th>
              <th scope="col">Details</th>
              <th scope="col">
                <span className="sr-only">Documentation</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {components.map((c) => (
              <ComponentRow key={c.id} component={c} />
            ))}
          </tbody>
        </table>
      </div>
      <InfrastructureReadinessSection infrastructure={data.infrastructure} services={getServiceConfig()} />
      <details className="mt-5">
        <summary>What the statuses mean</summary>
        <dl className="mt-2">
          {ORDER.map((s) => (
            <div key={s} className="mb-1">
              <dt className="inline">
                <ReadinessBadge status={s} />
              </dt>{' '}
              <dd className="inline">{READINESS_STATUS[s].meaning}</dd>
            </div>
          ))}
        </dl>
      </details>
    </>
  );
}

function ComponentRow({ component }: { component: ReadinessComponent }) {
  return (
    <tr data-testid="readiness-row" data-component={component.id}>
      <th scope="row" className="text-left font-medium">
        {component.name}
      </th>
      <td>
        <ReadinessBadge status={component.status} />
      </td>
      <td className="wrap-anywhere">{component.detail}</td>
      <td>
        {component.docs && component.docs.startsWith('/docs/') ? (
          <Link to={component.docs} aria-label={`Documentation: ${component.name}`}>
            Docs
          </Link>
        ) : null}
      </td>
    </tr>
  );
}
