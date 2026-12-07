/**
 * One AI Project Manager analysis page: project selection, a feature-specific request form, the run (polled until
 * finished, with "Simulated" and estimated-cost labels), its rendering and the earlier runs of the feature.
 */
import { useEffect, useState, type ReactNode } from 'react';
import { useSearchParams } from 'react-router';
import { Notice } from '../../../../components/States';
import type { AiRun } from '../../../../types/aiPm';
import {
  AiGateNotice,
  NotConfigured,
  ProjectSelect,
  RunError,
  RunHistory,
  RunView,
  useAiGate,
  usePmApi,
  useProjects,
  useRun,
} from './pmKit';

export interface FormProps {
  disabled: boolean;
  busy: boolean;
  onSubmit: (input: Record<string, unknown>) => void;
}

export function FeaturePage<O>({
  feature,
  title,
  description,
  needsProject = true,
  form,
  render,
}: {
  feature: string;
  title: string;
  description: ReactNode;
  needsProject?: boolean;
  form: (props: FormProps) => ReactNode;
  render: (output: O, run: AiRun<O>) => ReactNode;
}) {
  const pm = usePmApi();
  const gate = useAiGate();
  const { projects } = useProjects();
  const [params, setParams] = useSearchParams();
  const projectId = params.get('project') ?? '';
  const runParam = params.get('run');
  const { run, error, busy, start, open } = useRun(pm);
  const [started, setStarted] = useState(0);

  useEffect(() => {
    if (runParam) void open(runParam);
  }, [runParam, open]);

  if (!pm) return <NotConfigured />;

  const setProject = (id: string) => {
    const next = new URLSearchParams(params);
    if (id) next.set('project', id);
    else next.delete('project');
    next.delete('run');
    setParams(next, { replace: true });
  };
  const missingProject = needsProject && !projectId;
  const disabled = !gate.canRun || missingProject;

  return (
    <div className="flex flex-col gap-4">
      <section className="card flex flex-col gap-3" aria-label={title}>
        <div>
          <h2 className="mt-0 mb-1 text-lg">{title}</h2>
          <p className="m-0 text-muted">{description}</p>
        </div>
        <AiGateNotice gate={gate} />
        {needsProject && <ProjectSelect projects={projects} value={projectId} onChange={setProject} />}
        {missingProject && <Notice kind="info">Choose a project to analyse.</Notice>}
        {form({
          disabled,
          busy,
          onSubmit: (input) => {
            setStarted((n) => n + 1);
            void start(feature, input, needsProject ? projectId : null);
          },
        })}
        <RunError error={error} />
      </section>
      <RunView<O> run={run} render={render} />
      <RunHistory
        pm={pm}
        feature={feature}
        projectId={needsProject ? projectId : undefined}
        onOpen={(id) => void open(id)}
        refreshKey={`${started}:${run?.status ?? ''}`}
      />
    </div>
  );
}

export function SubmitButton({ disabled, busy, label }: { disabled: boolean; busy: boolean; label: string }) {
  return (
    <div>
      <button type="submit" className="btn btn-primary" disabled={disabled || busy}>
        {busy ? 'Requesting…' : label}
      </button>
    </div>
  );
}
