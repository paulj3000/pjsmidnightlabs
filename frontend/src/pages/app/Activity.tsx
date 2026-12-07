import { ActivityTimeline } from '../../components/ActivityTimeline';
import { PageHeader } from '../../components/Platform';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useApi } from '../../services/ApiContext';

export default function Activity() {
  useDocumentTitle('Activity');
  const api = useApi();
  // The overview supplies the project/repository/agent filter options; the timeline works without it.
  const overview = useAutoRefresh((signal) => api.getOverview({}, signal), 'activity-options', 300_000);
  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        title="Activity"
        description="Agent reports, GitHub events and project changes in one timeline. Heartbeats are hidden unless you include them."
      />
      <ActivityTimeline urlState options={overview.data?.options} title="Timeline" />
    </div>
  );
}
