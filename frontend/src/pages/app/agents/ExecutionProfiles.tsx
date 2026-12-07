import { Link, useNavigate, useSearchParams } from 'react-router';
import { AgentsNav } from '../../../components/infrastructure/InfraKit';
import { executionProfileLink } from '../../../components/infrastructure/links';
import { ExecutionProfileForm } from '../../../components/infrastructure/ProfileForms';
import { PageHeader } from '../../../components/Platform';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import { COMMAND_TEMPLATE_LABELS, providerLabel } from '../../../utils/orchestratorLabels';
import { STACKED_TABLE, useLoader } from '../qa/pageKit';

export default function ExecutionProfiles() {
  useDocumentTitle('Execution profiles');
  const api = useApi();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const creating = params.get('new') === '1';
  const state = useLoader((signal) => api.orchestrator.listExecutionProfiles(signal), 'execution-profiles');

  const setCreating = (on: boolean) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (on) next.set('new', '1');
        else next.delete('new');
        return next;
      },
      { replace: true },
    );

  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        title="Execution profiles"
        description="How an agent is started on a host: a fixed command template with validated parameters, an environment allowlist and limits."
        actions={
          !creating && (
            <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}>
              New execution profile
            </button>
          )
        }
      />
      <AgentsNav />
      {creating && (
        <section className="card" aria-labelledby="new-exec-heading">
          <h2 id="new-exec-heading">New execution profile</h2>
          <ExecutionProfileForm
            submitLabel="Create execution profile"
            onCancel={() => setCreating(false)}
            onSubmit={async (input) => {
              const created = await api.orchestrator.createExecutionProfile(input);
              navigate(executionProfileLink(created.execution_profile_id));
            }}
          />
        </section>
      )}
      <section className="card" aria-label="Execution profiles">
        {state.loading && <Loading label="Loading execution profiles…" />}
        {state.error && !state.data && <ErrorState message={errorMessage(state.error)} />}
        {state.data &&
          (state.data.length === 0 ? (
            <EmptyState title="No execution profiles yet" />
          ) : (
            <div className="overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Provider</th>
                    <th>Command template</th>
                    <th>Limits</th>
                  </tr>
                </thead>
                <tbody>
                  {state.data.map((p) => (
                    <tr key={p.execution_profile_id} data-testid="execution-profile-row">
                      <td>
                        <Link
                          to={executionProfileLink(p.execution_profile_id)}
                          className="font-semibold wrap-anywhere"
                        >
                          {p.name}
                        </Link>
                      </td>
                      <td>
                        {providerLabel(p.provider)}
                        {p.provider === 'copilot_cli' && (
                          <span className="badge badge-warn ml-1">Unverified</span>
                        )}
                      </td>
                      <td>{COMMAND_TEMPLATE_LABELS[p.command_template] ?? p.command_template}</td>
                      <td className="tabular-nums">
                        {Math.round(p.max_duration_seconds / 60)} min ·{' '}
                        {Math.round(p.max_output_bytes / 1000)} kB
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
      </section>
    </div>
  );
}
