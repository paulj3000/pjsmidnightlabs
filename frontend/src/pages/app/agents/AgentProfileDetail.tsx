import { useState } from 'react';
import { Link, useParams } from 'react-router';
import { AgentsNav } from '../../../components/infrastructure/InfraKit';
import { AgentProfileForm } from '../../../components/infrastructure/ProfileForms';
import { PageHeader } from '../../../components/Platform';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import { formatDateTime } from '../../../utils/format';
import { modelProviderLabel, providerLabel, roleLabel } from '../../../utils/orchestratorLabels';
import { useLoader } from '../qa/pageKit';

export default function AgentProfileDetail() {
  const { agentProfileId = '' } = useParams();
  const api = useApi();
  const state = useLoader(
    (signal) => api.orchestrator.getAgentProfile(agentProfileId, signal),
    `agent-profile:${agentProfileId}`,
  );
  const [saved, setSaved] = useState(false);
  const profile = state.data;
  useDocumentTitle(profile ? `Agent profile ${profile.name}` : 'Agent profile');

  if (state.loading) return <Loading label="Loading agent profile…" />;
  if (!profile)
    return (
      <ErrorState
        title="Agent profile not found"
        message={errorMessage(state.error)}
        action={<Link to="/agents/profiles">Back to agent profiles</Link>}
      />
    );

  return (
    <div className="mx-auto max-w-[1100px]">
      <PageHeader
        breadcrumb={<Link to="/agents/profiles">Agent profiles</Link>}
        title={profile.name}
        description={`${roleLabel(profile.role)} · ${providerLabel(profile.provider)}${
          profile.model_provider
            ? ` · ${modelProviderLabel(profile.model_provider)}${profile.model_provider_source === 'derived' ? ' (derived)' : ''}`
            : ''
        }${profile.model ? ` · ${profile.model}` : ''} · version ${profile.version}, updated ${formatDateTime(profile.updated_at)}`}
        actions={
          <Link
            to={`/orchestrator?agent_profile_id=${encodeURIComponent(profile.agent_profile_id)}`}
            className="btn btn-secondary btn-sm"
          >
            Execution sessions
          </Link>
        }
      />
      <AgentsNav />
      {saved && <Notice kind="success">Agent profile saved.</Notice>}
      <section className="card" aria-label="Edit agent profile">
        <AgentProfileForm
          key={profile.version}
          profile={profile}
          submitLabel="Save changes"
          onReload={state.reload}
          onSubmit={async (input) => {
            setSaved(false);
            const next = await api.orchestrator.updateAgentProfile(profile.agent_profile_id, input);
            state.setData(next);
            setSaved(true);
          }}
        />
      </section>
    </div>
  );
}
