/**
 * Visual QA (§30). Off by default and per project: an owner enables it below. It reviews only evidence already
 * uploaded to this account and, in this version, only its metadata (file name, type, size, tester notes when
 * allowed) — image bytes are never sent to a provider and evidence is never made public.
 */
import { useState } from 'react';
import { useSearchParams } from 'react-router';
import { ErrorState, Loading, Notice } from '../../../../components/States';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { errorMessage } from '../../../../services/apiClient';
import type { AiQaSettings } from '../../../../types/aiQa';
import { QA_FEATURES, type VisualReviewOutput } from '../../../../types/aiQa';
import { labelize } from '../../../../utils/format';
import { useLoader } from '../../qa/pageKit';
import { FeaturePage, SubmitButton } from '../pm/FeaturePage';
import { Evidence, PlainText, Section, TextList } from '../pm/pmKit';
import { Field, NeverPassedNote, splitList, useQaApi } from './qaKit';

export function VisualReviewView({ o }: { o: VisualReviewOutput }) {
  return (
    <div className="flex flex-col gap-3" data-testid="visual-review">
      <PlainText>{o.summary}</PlainText>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {o.observations.map((x, i) => (
          <li key={i} className="rounded-control border border-line p-2" data-testid="visual-observation">
            <div className="flex flex-wrap items-baseline gap-2">
              <strong className="wrap-anywhere">{x.title}</strong>
              <span className="text-[0.8rem] text-muted">{labelize(x.category)}</span>
              <span className="text-[0.75rem]" data-testid="observation-kind">
                {x.kind === 'inferred_cause' ? 'Inferred cause (unverified)' : 'Observation'}
              </span>
            </div>
            <PlainText>{x.detail}</PlainText>
            <Evidence refs={x.evidence_refs} />
          </li>
        ))}
      </ul>
      {o.comparisons.length > 0 && (
        <Section title="Comparisons">
          {o.comparisons.map((c, i) => (
            <div key={i} className="text-[0.85rem]">
              <code>{c.expected_ref}</code> vs <code>{c.actual_ref}</code>
              <TextList items={c.differences} />
            </div>
          ))}
        </Section>
      )}
      <Section title="Needs interactive verification">
        <TextList items={o.requires_interactive_verification} empty="None." />
      </Section>
      <Section title="Limitations">
        <TextList items={o.limitations} empty="None." />
      </Section>
      <NeverPassedNote />
    </div>
  );
}

export function VisualQaSettings({ projectId }: { projectId: string }) {
  const qa = useQaApi();
  const state = useLoader(
    (signal) => (qa ? qa.getSettings(signal) : Promise.resolve(undefined)),
    `qa-settings:${!!qa}`,
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (!qa) return null;
  if (state.error) return <ErrorState message={errorMessage(state.error)} />;
  const s = state.data;
  if (!s) return <Loading label="Loading visual QA settings…" />;
  const enabledHere = s.visual_qa_enabled && !!projectId && s.visual_qa_project_ids.includes(projectId);
  const save = async (patch: Partial<AiQaSettings>) => {
    setSaving(true);
    setError(null);
    try {
      state.setData(await qa.putSettings({ ...patch, version: s.version }));
    } catch (e) {
      setError(e);
    } finally {
      setSaving(false);
    }
  };
  const toggleProject = () => {
    const ids = enabledHere
      ? s.visual_qa_project_ids.filter((p) => p !== projectId)
      : [...s.visual_qa_project_ids, projectId];
    void save({ visual_qa_enabled: ids.length > 0, visual_qa_project_ids: ids });
  };
  return (
    <section className="card flex flex-col gap-2" aria-label="Visual QA settings">
      <h2 className="m-0 text-base">Visual QA settings</h2>
      <p className="m-0 text-[0.85rem]" data-testid="visual-status">
        {enabledHere ? 'Visual QA is enabled for this project.' : 'Visual QA is off for this project.'}
      </p>
      {s.note && <p className="m-0 text-[0.75rem] text-muted">{s.note}</p>}
      {projectId && (
        <div>
          <button type="button" className="btn" disabled={saving} onClick={toggleProject}>
            {enabledHere ? 'Disable for this project' : 'Enable for this project'}
          </button>
        </div>
      )}
      <label className="flex items-center gap-2 text-[0.85rem]">
        <input
          type="checkbox"
          checked={s.visual_qa_include_notes}
          disabled={saving}
          onChange={(e) => void save({ visual_qa_include_notes: e.target.checked })}
        />
        Include tester notes on evidence
      </label>
      <label className="flex items-center gap-2 text-[0.85rem]">
        <input
          type="checkbox"
          checked={s.visual_qa_allow_external_providers}
          disabled={saving}
          onChange={(e) => void save({ visual_qa_allow_external_providers: e.target.checked })}
        />
        Allow external AI providers (off: only Simulated or local providers)
      </label>
      {error ? <Notice kind="error">{errorMessage(error)}</Notice> : null}
    </section>
  );
}

export default function VisualReview() {
  useDocumentTitle('AI visual QA');
  const [params] = useSearchParams();
  const projectId = params.get('project') ?? '';
  const [evidenceIds, setEvidenceIds] = useState('');
  const [question, setQuestion] = useState('');
  const ids = splitList(evidenceIds);
  return (
    <div className="flex flex-col gap-4">
      <VisualQaSettings projectId={projectId} />
      <FeaturePage<VisualReviewOutput>
        feature={QA_FEATURES.visual}
        title="Visual QA review"
        description="Reviews evidence you already uploaded to this account (metadata only in this version). Observations are separated from inferred causes; nothing is published."
        form={({ disabled, busy, onSubmit }) => (
          <form
            className="flex flex-col gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (ids.length)
                onSubmit({ evidence_ids: ids, ...(question.trim() ? { question: question.trim() } : {}) });
            }}
          >
            <Field label="Evidence ids (comma separated)">
              <input value={evidenceIds} onChange={(e) => setEvidenceIds(e.target.value)} />
            </Field>
            <Field label="Question (optional)">
              <textarea
                rows={2}
                maxLength={1000}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
              />
            </Field>
            <SubmitButton disabled={disabled || !ids.length} busy={busy} label="Review evidence" />
          </form>
        )}
        render={(o) => <VisualReviewView o={o} />}
      />
    </div>
  );
}
