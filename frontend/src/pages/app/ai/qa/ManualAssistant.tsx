/**
 * Manual QA assistant (§29): helps a tester prepare, observe, report an issue or retest. It drafts a defect report
 * and corrective tasks as recommendations; it never records a step or a run result.
 */
import { useState } from 'react';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { QA_FEATURES, type ManualAssistantOutput } from '../../../../types/aiQa';
import { labelize } from '../../../../utils/format';
import { FeaturePage, SubmitButton } from '../pm/FeaturePage';
import { Evidence, PlainText, Section, SeverityText, TextList } from '../pm/pmKit';
import { CaseRefList, Field, Missing, NeverPassedNote } from './qaKit';

const MODES = ['prepare', 'observe', 'report_issue', 'retest'] as const;

export function ManualAssistantView({ o }: { o: ManualAssistantOutput }) {
  return (
    <div className="flex flex-col gap-3" data-testid="manual-assistant">
      <PlainText>{o.summary}</PlainText>
      <Section title="Prerequisites">
        <TextList items={o.prerequisites} empty="None." />
      </Section>
      {o.steps.length > 0 && (
        <Section title="Steps">
          <ol className="m-0 flex flex-col gap-1 pl-5 text-[0.85rem]">
            {o.steps.map((s, i) => (
              <li key={i} className="wrap-anywhere">
                {s.instruction} — <span className="text-muted">expected: {s.expected_behavior}</span>
              </li>
            ))}
          </ol>
        </Section>
      )}
      {o.error_interpretation && (
        <Section title="Possible interpretation (not verified)">
          <PlainText>{o.error_interpretation}</PlainText>
        </Section>
      )}
      <Section title="Suggested screenshots">
        <TextList items={o.suggested_screenshots} empty="None." />
      </Section>
      {o.defect_report.map((d, i) => (
        <Section key={i} title="Draft defect report">
          <div className="rounded-control border border-line p-2" data-testid="draft-defect">
            <div className="flex flex-wrap items-baseline gap-2">
              <strong className="wrap-anywhere">{d.title}</strong>
              <SeverityText value={d.severity} />
              <span className="text-[0.75rem] text-muted">Proposed — needs approval</span>
            </div>
            <PlainText>{d.description}</PlainText>
            <div className="text-[0.85rem]">
              <strong>Severity reasoning:</strong> {d.severity_reasoning}
            </div>
            <TextList items={d.reproduction_steps} />
            <div className="text-[0.85rem]">
              <strong>Expected:</strong> {d.expected_behavior} · <strong>Actual:</strong> {d.actual_behavior}
            </div>
            <Evidence refs={d.evidence_refs} />
          </div>
        </Section>
      ))}
      {o.corrective_prompt && (
        <Section title="Draft corrective prompt (not sent)">
          <PlainText className="text-[0.85rem]">{o.corrective_prompt}</PlainText>
        </Section>
      )}
      <CaseRefList title="Related cases" items={o.related_cases} />
      <CaseRefList title="Regression suggestions" items={o.regression_suggestions} />
      <Section title="Retest instructions">
        <TextList items={o.retest_instructions} empty="None." />
      </Section>
      <Missing items={o.missing_information} />
      <NeverPassedNote />
    </div>
  );
}

export default function ManualAssistant() {
  useDocumentTitle('AI manual QA assistant');
  const [mode, setMode] = useState<string>('prepare');
  const [caseId, setCaseId] = useState('');
  const [defectId, setDefectId] = useState('');
  const [observation, setObservation] = useState('');
  return (
    <FeaturePage<ManualAssistantOutput>
      feature={QA_FEATURES.manual}
      title="Manual QA assistant"
      description="Guidance while you test: preparation, interpreting what you observed, a draft defect report and retest instructions. You record results yourself."
      form={({ disabled, busy, onSubmit }) => (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            onSubmit({
              mode,
              ...(caseId.trim() ? { case_id: caseId.trim() } : {}),
              ...(defectId.trim() ? { defect_id: defectId.trim() } : {}),
              ...(observation.trim() ? { observation: observation.trim() } : {}),
            });
          }}
        >
          <Field label="Mode">
            <select value={mode} onChange={(e) => setMode(e.target.value)}>
              {MODES.map((m) => (
                <option key={m} value={m}>
                  {labelize(m)}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Test case id (optional)">
            <input maxLength={40} value={caseId} onChange={(e) => setCaseId(e.target.value)} />
          </Field>
          <Field label="Defect id (optional)">
            <input maxLength={40} value={defectId} onChange={(e) => setDefectId(e.target.value)} />
          </Field>
          <Field label="Observation (optional)">
            <textarea
              rows={4}
              maxLength={4000}
              value={observation}
              onChange={(e) => setObservation(e.target.value)}
            />
          </Field>
          <SubmitButton disabled={disabled} busy={busy} label="Ask the assistant" />
        </form>
      )}
      render={(o) => <ManualAssistantView o={o} />}
    />
  );
}
