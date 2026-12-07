/** Status badges for jobs and hosts. Labels come from utils/orchestratorLabels; rendered as text. */
import {
  badgeClass,
  hostStatusLabel,
  hostStatusTone,
  jobStatusLabel,
  jobStatusTone,
} from '../../utils/orchestratorLabels';

export function JobStatusBadge({ status }: { status: string | null | undefined }) {
  return <span className={badgeClass(jobStatusTone(status))}>{jobStatusLabel(status)}</span>;
}

export function HostStatusBadge({ status }: { status: string | null | undefined }) {
  return <span className={badgeClass(hostStatusTone(status))}>{hostStatusLabel(status)}</span>;
}

/** Labels data that came from an agent/host report, as opposed to something a person verified. */
export function AgentReportedBadge() {
  return (
    <span className="badge badge-outline-muted" title="Reported by the agent; not verified by a person">
      Agent-reported
    </span>
  );
}
