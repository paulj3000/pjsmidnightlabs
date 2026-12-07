import type { Host, HostIsolation, LimitEnforcement, ResourceLimit } from '../../types/orchestrator';

const LIMITS: Array<{ id: ResourceLimit; label: string }> = [
  { id: 'max_concurrent_jobs', label: 'Concurrent jobs' },
  { id: 'max_duration', label: 'Maximum duration' },
  { id: 'cpu', label: 'CPU' },
  { id: 'memory', label: 'Memory' },
  { id: 'process_count', label: 'Process count' },
  { id: 'min_disk_free', label: 'Minimum free disk' },
  { id: 'max_log_bytes', label: 'Log size' },
  { id: 'max_artifact_bytes', label: 'Artifact (file) size' },
];

const STATUS: Record<LimitEnforcement, { label: string; tone: string; help: string }> = {
  enforced: { label: 'Enforced', tone: 'good', help: 'Configured and applied on the host.' },
  unavailable: {
    label: 'Unavailable',
    tone: 'warn',
    help: 'Configured, but the mechanism is not usable on this host (for example no systemd user manager).',
  },
  unsupported: {
    label: 'Unsupported',
    tone: 'bad',
    help: 'Configured, but this operating system cannot enforce it.',
  },
  not_configured: {
    label: 'Not configured',
    tone: 'neutral',
    help: 'No local value is set in the host configuration.',
  },
};

const ISOLATION: Record<HostIsolation, string> = {
  systemd_scope: 'systemd user scope (cgroup v2)',
  rlimit: 'Process resource limits (rlimit)',
  none: 'None',
};

/** Per-limit enforcement status as reported by the host's Orchestrator (read-only; set in its local config). */
export function ResourceLimitsPanel({ host }: { host: Host }) {
  const reported = host.resource_enforcement ?? {};
  const known = Object.keys(reported).length > 0;
  return (
    <section className="card" aria-labelledby="resource-limits-heading">
      <h2 id="resource-limits-heading">Resource limits</h2>
      {!known ? (
        <p className="text-muted">
          This host has not reported resource-limit enforcement yet (Orchestrator 0.5.1 or later reports it
          with every heartbeat).
        </p>
      ) : (
        <>
          <p className="mb-3 text-[0.9rem] text-muted">
            Isolation:{' '}
            <strong>{host.isolation ? (ISOLATION[host.isolation] ?? host.isolation) : 'Unknown'}</strong>.
            Limits are configured on the host itself; the website can only see whether they are enforced.
          </p>
          <table className="table" aria-label="Resource limit enforcement">
            <thead>
              <tr>
                <th scope="col">Limit</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {LIMITS.map(({ id, label }) => {
                const value = reported[id];
                const status = value ? STATUS[value] : undefined;
                return (
                  <tr key={id}>
                    <td>{label}</td>
                    <td>
                      {status ? (
                        <span className={`badge badge-${status.tone}`} title={status.help}>
                          {status.label}
                        </span>
                      ) : (
                        <span className="text-muted">Not reported</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </>
      )}
    </section>
  );
}
