import { useState } from 'react';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { PM_FEATURES, type RisksOutput } from '../../../../types/aiPm';
import { labelize } from '../../../../utils/format';
import { FeaturePage, SubmitButton } from './FeaturePage';
import { Evidence, PlainText, Section, SeverityText, TextList } from './pmKit';

const SEVERITIES = ['critical', 'high', 'medium', 'low'] as const;

export function RiskList({ o }: { o: RisksOutput }) {
  const [severity, setSeverity] = useState('');
  const risks = o.risks.filter((r) => !severity || r.severity === severity);
  return (
    <div className="flex flex-col gap-3" data-testid="risks">
      <PlainText>{o.summary}</PlainText>
      <label className="flex max-w-xs flex-col gap-1 text-[0.85rem]">
        Severity
        <select
          aria-label="Filter by severity"
          value={severity}
          onChange={(e) => setSeverity(e.target.value)}
        >
          <option value="">All severities</option>
          {SEVERITIES.map((s) => (
            <option key={s} value={s}>
              {labelize(s)}
            </option>
          ))}
        </select>
      </label>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {risks.map((r, i) => (
          <li key={i} className="rounded-control border border-line p-2" data-testid="risk">
            <div className="flex flex-wrap items-baseline gap-2">
              <strong className="wrap-anywhere">{r.title}</strong>
              <SeverityText value={r.severity} />
              <span className="text-[0.8rem] text-muted">{labelize(r.category)}</span>
            </div>
            <PlainText>{r.description}</PlainText>
            <div className="text-[0.85rem]">
              <strong>Mitigation:</strong> {r.mitigation}
            </div>
            {r.owner_decision && (
              <div className="text-[0.85rem]">
                <strong>Owner decision:</strong> {r.owner_decision}
              </div>
            )}
            {r.affected_task_ids.length > 0 && (
              <div className="text-[0.75rem] text-muted">
                Affected tasks: {r.affected_task_ids.join(', ')}
              </div>
            )}
            <Evidence refs={r.evidence_refs} />
          </li>
        ))}
      </ul>
      {risks.length === 0 && <p className="text-muted">No risks at this severity.</p>}
      <Section title="Critical path">
        <PlainText>{o.critical_path.summary}</PlainText>
        <Evidence refs={o.critical_path.evidence_refs} />
      </Section>
      <Section title="Missing information">
        <TextList items={o.missing_information} empty="None reported." />
      </Section>
      <p className="m-0 text-[0.75rem] text-muted">
        Severities are qualitative judgements, not measured probabilities.
      </p>
    </div>
  );
}

export default function Risks() {
  useDocumentTitle('AI risk analysis');
  return (
    <FeaturePage<RisksOutput>
      feature={PM_FEATURES.risks}
      title="Risk and dependency analysis"
      description="Critical path, dependency cycles, overdue milestones, work in progress, critical defects and release gaps, with mitigations and decisions for you."
      form={({ disabled, busy, onSubmit }) => (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            onSubmit({});
          }}
        >
          <SubmitButton disabled={disabled} busy={busy} label="Analyse risks" />
        </form>
      )}
      render={(o) => <RiskList o={o} />}
    />
  );
}
