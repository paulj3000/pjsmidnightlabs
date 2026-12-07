import { useState } from 'react';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { PM_FEATURES, type StatusOutput } from '../../../../types/aiPm';
import { labelize } from '../../../../utils/format';
import { FeaturePage, SubmitButton } from './FeaturePage';
import { Evidence, FindingList, PlainText, Section, SeverityText, TextList } from './pmKit';

export function StatusReport({ o }: { o: StatusOutput }) {
  return (
    <div className="flex flex-col gap-3" data-testid="status-report">
      <div className="flex flex-wrap items-baseline gap-2">
        <strong>Health: {labelize(o.health)}</strong>
        <span className="text-muted">
          Release readiness: {labelize(o.release_readiness?.verdict ?? 'unknown')} (owner verification
          required)
        </span>
      </div>
      <Section title="Executive summary">
        <PlainText>{o.executive_summary}</PlainText>
      </Section>
      <Section title="Current status">
        <PlainText>{o.current_status}</PlainText>
      </Section>
      <Section title="Development progress">
        <PlainText>{o.development_progress}</PlainText>
      </Section>
      <Section title="QA progress">
        <PlainText>{o.qa_progress}</PlainText>
      </Section>
      <FindingList title="Critical blockers" items={o.critical_blockers} />
      <FindingList title="Outstanding work" items={o.outstanding_work} />
      <FindingList title="Accomplishments" items={o.accomplishments} />
      <FindingList title="Integration risks" items={o.integration_risks} />
      <FindingList title="Security concerns" items={o.security_concerns} />
      <Section title="Agent utilization">
        <PlainText>{o.agent_utilization}</PlainText>
      </Section>
      {o.recommended_next_actions?.length > 0 && (
        <Section title="Recommended next actions">
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {o.recommended_next_actions.map((a, i) => (
              <li key={i} className="rounded-control border border-line p-2" data-testid="next-action">
                <div className="flex flex-wrap items-baseline gap-2">
                  <strong className="wrap-anywhere">{a.action}</strong>
                  <SeverityText value={a.priority} />
                </div>
                <PlainText>{a.rationale}</PlainText>
                <Evidence refs={a.evidence_refs} />
              </li>
            ))}
          </ul>
        </Section>
      )}
      <Section title="Release readiness">
        <PlainText>{o.release_readiness?.rationale}</PlainText>
        <Evidence refs={o.release_readiness?.evidence_refs} />
      </Section>
      <Section title="Missing evidence">
        <TextList items={o.missing_evidence} empty="None reported." />
      </Section>
      {o.limitations && <PlainText className="text-[0.8rem] text-muted">{o.limitations}</PlainText>}
    </div>
  );
}

export default function ProjectStatus() {
  useDocumentTitle('AI project status');
  const [focus, setFocus] = useState('');
  return (
    <FeaturePage<StatusOutput>
      feature={PM_FEATURES.status}
      title="Project status analysis"
      description="Health, progress against milestones, blockers, QA status and risks, with evidence from your project data. Percentages come only from measured counts."
      form={({ disabled, busy, onSubmit }) => (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            onSubmit(focus.trim() ? { focus: focus.trim() } : {});
          }}
        >
          <label className="flex flex-col gap-1 text-[0.85rem]">
            Focus (optional)
            <input value={focus} maxLength={300} onChange={(e) => setFocus(e.target.value)} />
          </label>
          <SubmitButton disabled={disabled} busy={busy} label="Analyse project status" />
        </form>
      )}
      render={(o) => <StatusReport o={o} />}
    />
  );
}
