import { useEffect, useState } from 'react';
import { useApi } from '../../services/ApiContext';
import type { AgentProfile, Host } from '../../types/orchestrator';
import type { Project } from '../../types/platform';

/** Projects, hosts and agent profiles for filter/select options. Best-effort: failures leave a list empty. */
export function useOrchestratorOptions({
  hosts = false,
  profiles = false,
}: { hosts?: boolean; profiles?: boolean } = {}) {
  const api = useApi();
  const [projects, setProjects] = useState<Project[]>([]);
  const [hostList, setHosts] = useState<Host[]>([]);
  const [profileList, setProfiles] = useState<AgentProfile[]>([]);

  useEffect(() => {
    const controller = new AbortController();
    const ignore = () => undefined;
    api
      .listProjects({ limit: 100, sort: 'name' }, controller.signal)
      .then((res) => setProjects(res.data.items))
      .catch(ignore);
    if (hosts) api.orchestrator.listHosts(controller.signal).then(setHosts).catch(ignore);
    if (profiles) api.orchestrator.listAgentProfiles({}, controller.signal).then(setProfiles).catch(ignore);
    return () => controller.abort();
  }, [api, hosts, profiles]);

  return { projects, hosts: hostList, profiles: profileList };
}
