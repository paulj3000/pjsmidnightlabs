import { useState } from 'react';
import { Link } from 'react-router';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { PM_FEATURES, type PrioritizationOutput } from '../../../../types/aiPm';
import { labelize } from '../../../../utils/format';
import { FeaturePage, SubmitButton } from './FeaturePage';
import { Evidence, PlainText, Section, TextList } from './pmKit';

function count(links: Record<string, unknown> | null | undefined): number {
  const ids = links?.recommendation_ids;
  return Array.isArray(ids) ? ids.length : 0;
}

export function RankedBacklog({ o, proposed }: { o: PrioritizationOutput; proposed: number }) {
  return (
    <div className="flex flex-col gap-3" data-testid="ranked-backlog">
      <PlainText>{o.summary}</PlainText>
      <p className="m-0 text-[0.85rem]">
        {proposed} priority change(s) proposed for review. No priority was changed;{' '}
        <Link to="/ai/recommendations">review them in the Recommendation Center</Link>.
      </p>
      <ol className="m-0 flex flex-col gap-2 pl-5">
        {o.ranked.map((r) => (
          <li key={`${r.rank}-${r.task_id}`} data-testid="ranked-task">
            <div className="flex flex-wrap items-baseline gap-2">
              <code>{r.task_id}</code>
              <strong>{labelize(r.classification)}</strong>
              <span className="text-[0.8rem] text-muted">
                Recommended priority: {labelize(r.recommended_priority)}
              </span>
            </div>
            <PlainText>{r.reasoning}</PlainText>
            {r.factors.length > 0 && (
              <div className="text-[0.75rem] text-muted">Factors: {r.factors.map(labelize).join(', ')}</div>
            )}
            <Evidence refs={r.evidence_refs} />
          </li>
        ))}
      </ol>
      <Section title="Owner decisions">
        <TextList items={o.owner_decisions} empty="None." />
      </Section>
      <Section title="Missing information">
        <TextList items={o.missing_information} empty="None reported." />
      </Section>
    </div>
  );
}

export default function Prioritization() {
  useDocumentTitle('AI task prioritization');
  const [priorities, setPriorities] = useState('');
  return (
    <FeaturePage<PrioritizationOutput>
      feature={PM_FEATURES.prioritization}
      title="Task prioritization"
      description="An explainable ranking of the open backlog. Priority changes are only proposed; you approve them individually or as a plan."
      form={({ disabled, busy, onSubmit }) => (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            onSubmit(priorities.trim() ? { owner_priorities: priorities.trim() } : {});
          }}
        >
          <label className="flex flex-col gap-1 text-[0.85rem]">
            Your priorities (optional)
            <textarea
              rows={3}
              maxLength={1500}
              value={priorities}
              onChange={(e) => setPriorities(e.target.value)}
            />
          </label>
          <SubmitButton disabled={disabled} busy={busy} label="Prioritize backlog" />
        </form>
      )}
      render={(o, run) => <RankedBacklog o={o} proposed={count(run.links)} />}
    />
  );
}
