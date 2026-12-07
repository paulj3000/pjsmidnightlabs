import { useState } from 'react';
import { Link, useParams } from 'react-router';
import { AgentsNav } from '../../../components/infrastructure/InfraKit';
import { ExecutionProfileForm } from '../../../components/infrastructure/ProfileForms';
import { PageHeader } from '../../../components/Platform';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import { providerLabel } from '../../../utils/orchestratorLabels';
import { useLoader } from '../qa/pageKit';

export default function ExecutionProfileDetail() {
  const { executionProfileId = '' } = useParams();
  const api = useApi();
  const state = useLoader(
    (signal) => api.orchestrator.getExecutionProfile(executionProfileId, signal),
    `execution-profile:${executionProfileId}`,
  );
  const [saved, setSaved] = useState(false);
  const profile = state.data;
  useDocumentTitle(profile ? `Execution profile ${profile.name}` : 'Execution profile');

  if (state.loading) return <Loading label="Loading execution profile…" />;
  if (!profile)
    return (
      <ErrorState
        title="Execution profile not found"
        message={errorMessage(state.error)}
        action={<Link to="/agents/execution-profiles">Back to execution profiles</Link>}
      />
    );

  return (
    <div className="mx-auto max-w-[1100px]">
      <PageHeader
        breadcrumb={<Link to="/agents/execution-profiles">Execution profiles</Link>}
        title={profile.name}
        description={`${providerLabel(profile.provider)} · version ${profile.version}`}
      />
      <AgentsNav />
      {saved && <Notice kind="success">Execution profile saved.</Notice>}
      <section className="card" aria-label="Edit execution profile">
        <ExecutionProfileForm
          key={profile.version}
          profile={profile}
          submitLabel="Save changes"
          onReload={state.reload}
          onSubmit={async (input) => {
            setSaved(false);
            const next = await api.orchestrator.updateExecutionProfile(profile.execution_profile_id, input);
            state.setData(next);
            setSaved(true);
          }}
        />
      </section>
    </div>
  );
}
