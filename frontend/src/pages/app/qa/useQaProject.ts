import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router';
import { useApi } from '../../../services/ApiContext';
import type { Project } from '../../../types/platform';

const STORAGE_KEY = 'pml.qa.project';

function remembered(): string {
  try {
    return window.localStorage.getItem(STORAGE_KEY) ?? '';
  } catch {
    return '';
  }
}

/**
 * The project the QA section is working on. It lives in the `?project=` URL parameter (so links are
 * shareable), falls back to the last project used, then to the first active project.
 */
export function useQaProject() {
  const api = useApi();
  const [params, setParams] = useSearchParams();
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const fromUrl = params.get('project') ?? '';

  useEffect(() => {
    const controller = new AbortController();
    api
      .listProjects({ limit: 100, sort: 'name' }, controller.signal)
      .then((res) => setProjects(res.data.items))
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setError(err);
      });
    return () => controller.abort();
  }, [api]);

  const known = (id: string) => !!projects?.some((p) => p.project_id === id);
  let projectId = fromUrl;
  if (projects && !known(projectId)) {
    const saved = remembered();
    projectId = known(saved)
      ? saved
      : ((projects.find((p) => p.status !== 'archived') ?? projects[0])?.project_id ?? '');
  }

  useEffect(() => {
    if (!projectId) return;
    try {
      window.localStorage.setItem(STORAGE_KEY, projectId);
    } catch {
      /* storage unavailable: selection still works through the URL */
    }
  }, [projectId]);

  const setProjectId = useCallback(
    (id: string) => {
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (id) next.set('project', id);
          else next.delete('project');
          next.delete('cursor');
          return next;
        },
        { replace: true },
      );
    },
    [setParams],
  );

  const project = projects?.find((p) => p.project_id === projectId) ?? null;
  return { projectId, project, projects, loading: projects === null && !error, error, setProjectId };
}

/** Appends the current project to an in-app QA link, e.g. qaLink('/qa/plans/x', projectId). */
export function qaLink(path: string, projectId: string): string {
  if (!projectId) return path;
  const sep = path.includes('?') ? '&' : '?';
  return `${path}${sep}project=${encodeURIComponent(projectId)}`;
}
