import { Link } from 'react-router';
import { useApi } from '../../services/ApiContext';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { Notice } from '../States';

/** Warns when remote execution is off or the emergency stop is active (read from execution settings). */
export function ExecutionBanners() {
  const api = useApi();
  const { data } = useAutoRefresh((signal) => api.orchestrator.getSettings(signal), 'execution-settings');
  if (!data) return null;
  return (
    <div className="mb-4 flex flex-col gap-2" data-testid="execution-banners">
      {data.emergency_stop && (
        <Notice kind="error">
          <strong>Emergency stop is active.</strong> No job will be claimed and running jobs were asked to
          cancel.
          {data.emergency_stop_reason ? ` Reason: ${data.emergency_stop_reason}` : ''}{' '}
          <Link to="/infrastructure/settings">Execution settings</Link>
        </Notice>
      )}
      {!data.remote_execution_enabled && (
        <Notice kind="warning">
          <strong>Remote execution is disabled.</strong> Jobs can be drafted and approved, but no host will
          run them until remote execution is enabled.{' '}
          <Link to="/infrastructure/settings">Execution settings</Link>
        </Notice>
      )}
    </div>
  );
}
