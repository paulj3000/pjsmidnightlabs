import { useState } from 'react';
import { Link } from 'react-router';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { PM_FEATURES, type PlanOutput } from '../../../../types/aiPm';
import { labelize } from '../../../../utils/format';
import { FeaturePage, SubmitButton } from './FeaturePage';
import { Evidence, PlainText, Section, TextList } from './pmKit';

export function PlanView({ o }: { o: PlanOutput }) {
  return (
    <div className="flex flex-col gap-3" data-testid="plan">
      <PlainText>{o.summary}</PlainText>
      <p className="m-0 text-[0.85rem]">
        Planned tasks are proposed, not created. Preview and approve them in the{' '}
        <Link to="/ai/recommendations">Recommendation Center</Link>; re-applying a plan never duplicates
        tasks.
      </p>
      <Section title="Confirmed requirements">
        <Evidence refs={o.confirmed_requirements.evidence_refs} />
        {o.confirmed_requirements.evidence_refs.length === 0 && (
          <p className="text-muted">No approved requirement was planned from.</p>
        )}
      </Section>
      <Section title="Objectives">
        <TextList items={o.objectives} empty="None." />
      </Section>
      <Section title="Scope">
        <PlainText>{o.scope}</PlainText>
      </Section>
      <Section title="Exclusions">
        <TextList items={o.exclusions} empty="None." />
      </Section>
      <Section title="Architecture considerations">
        <TextList items={o.architecture_considerations} empty="None." />
      </Section>
      <Section title="Tasks (AI recommendations)">
        {o.tasks.length === 0 ? (
          <p className="text-muted">No tasks planned.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-[0.85rem]">
              <thead>
                <tr>
                  <th scope="col">Key</th>
                  <th scope="col">Task</th>
                  <th scope="col">Type</th>
                  <th scope="col">Depends on</th>
                  <th scope="col">Workstream</th>
                  <th scope="col">Estimate (hours)</th>
                </tr>
              </thead>
              <tbody>
                {o.tasks.map((t) => (
                  <tr key={t.key} data-testid="plan-task">
                    <td>
                      <code>{t.key}</code>
                    </td>
                    <td>
                      <strong className="wrap-anywhere">{t.title}</strong>
                      <PlainText>{t.description}</PlainText>
                      <Evidence refs={t.evidence_refs} />
                    </td>
                    <td>{labelize(t.type)}</td>
                    <td>{t.depends_on.join(', ') || '—'}</td>
                    <td>{t.workstream}</td>
                    <td>
                      {t.estimate_hours.low}–{t.estimate_hours.high}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>
      <Section title="Milestones">
        <ul className="m-0 flex list-disc flex-col gap-1 pl-5">
          {o.milestones.map((m) => (
            <li key={m.name}>
              <strong>{m.name}</strong> — {m.task_keys.join(', ')}
              <PlainText>{m.description}</PlainText>
            </li>
          ))}
        </ul>
      </Section>
      <Section title="Integration strategy">
        <PlainText>{o.integration_strategy}</PlainText>
      </Section>
      <Section title="Test strategy">
        <PlainText>{o.test_strategy}</PlainText>
      </Section>
      <Section title="QA requirements">
        <TextList items={o.qa_requirements} empty="None." />
      </Section>
      <Section title="Security considerations">
        <TextList items={o.security_considerations} empty="None." />
      </Section>
      <Section title="Risks">
        <TextList items={o.risks} empty="None." />
      </Section>
      <Section title="Assumptions">
        <TextList items={o.assumptions} empty="None." />
      </Section>
      <Section title="Decisions for the owner">
        <TextList items={o.owner_decisions} empty="None." />
      </Section>
    </div>
  );
}

export default function DevelopmentPlanner() {
  useDocumentTitle('AI development planner');
  const [scope, setScope] = useState('small_feature');
  const [notes, setNotes] = useState('');
  return (
    <FeaturePage<PlanOutput>
      feature={PM_FEATURES.plan}
      title="Development planner"
      description="A development plan from your approved requirements: tasks, dependencies, milestones, workstreams and test strategy. Unapproved requirements are never planned from."
      form={({ disabled, busy, onSubmit }) => (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            onSubmit({ scope, ...(notes.trim() ? { notes: notes.trim() } : {}) });
          }}
        >
          <label className="flex flex-col gap-1 text-[0.85rem]">
            Scope
            <select value={scope} onChange={(e) => setScope(e.target.value)}>
              <option value="small_feature">Small feature</option>
              <option value="major_release">Major release</option>
              <option value="project">Entire project</option>
            </select>
          </label>
          <label className="flex flex-col gap-1 text-[0.85rem]">
            Notes (optional)
            <textarea rows={2} maxLength={2000} value={notes} onChange={(e) => setNotes(e.target.value)} />
          </label>
          <SubmitButton disabled={disabled} busy={busy} label="Create development plan" />
        </form>
      )}
      render={(o) => <PlanView o={o} />}
    />
  );
}
