import { Link, useNavigate, useSearchParams } from 'react-router';
import { AgentsNav, YesNo } from '../../../components/infrastructure/InfraKit';
import { agentProfileLink, hostLink } from '../../../components/infrastructure/links';
import { AgentProfileForm } from '../../../components/infrastructure/ProfileForms';
import { PageHeader } from '../../../components/Platform';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import { modelProviderLabel, providerLabel, roleLabel } from '../../../utils/orchestratorLabels';
import { STACKED_TABLE, useLoader } from '../qa/pageKit';

export default function AgentProfiles() {
  useDocumentTitle('Agent profiles');
  const api = useApi();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const creating = params.get('new') === '1';
  const state = useLoader((signal) => api.orchestrator.listAgentProfiles({}, signal), 'agent-profiles');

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
        title="Agent profiles"
        description="Configured execution agents: provider, role, host, repositories and limits. Each run of a profile is a job attempt."
        actions={
          !creating && (
            <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}>
              New agent profile
            </button>
          )
        }
      />
      <AgentsNav />
      {creating && (
        <section className="card" aria-labelledby="new-agent-heading">
          <h2 id="new-agent-heading">New agent profile</h2>
          <AgentProfileForm
            submitLabel="Create agent profile"
            onCancel={() => setCreating(false)}
            onSubmit={async (input) => {
              const created = await api.orchestrator.createAgentProfile(input);
              navigate(agentProfileLink(created.agent_profile_id));
            }}
          />
        </section>
      )}
      <section className="card" aria-label="Agent profiles">
        {state.loading && <Loading label="Loading agent profiles…" />}
        {state.error && !state.data && <ErrorState message={errorMessage(state.error)} />}
        {state.data &&
          (state.data.length === 0 ? (
            <EmptyState title="No agent profiles yet">
              Create a profile to describe which provider, host and repositories an execution agent uses.
            </EmptyState>
          ) : (
            <div className="overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Role</th>
                    <th>Runtime</th>
                    <th>Model provider</th>
                    <th>Host</th>
                    <th>Approval</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {state.data.map((p) => (
                    <tr key={p.agent_profile_id} data-testid="agent-profile-row">
                      <td>
                        <Link
                          to={agentProfileLink(p.agent_profile_id)}
                          className="font-semibold wrap-anywhere"
                        >
                          {p.name}
                        </Link>
                        {p.description && (
                          <div className="text-[0.8rem] text-muted wrap-anywhere">{p.description}</div>
                        )}
                      </td>
                      <td>{roleLabel(p.role)}</td>
                      <td>{providerLabel(p.provider)}</td>
                      <td>
                        {modelProviderLabel(p.model_provider)}
                        {p.model && (
                          <div className="text-[0.8rem] text-muted wrap-anywhere">
                            <code>{p.model}</code>
                          </div>
                        )}
                      </td>
                      <td>
                        {p.host_id ? (
                          <Link to={hostLink(p.host_id)}>
                            <code className="text-[0.82rem]">{p.host_id}</code>
                          </Link>
                        ) : (
                          'Any'
                        )}
                      </td>
                      <td>{p.approval_policy === 'always' ? 'Always' : 'Project policy'}</td>
                      <td>
                        <YesNo value={p.enabled} yes="Enabled" no="Disabled" />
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
