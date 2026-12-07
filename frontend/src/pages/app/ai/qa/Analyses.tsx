/**
 * AI QA analyses: QA manager report (§27), regression analysis (§31), coverage analysis (§32), defect analysis (§33)
 * and automated test failure analysis (§34). All advisory; proposals go to the Recommendation Center.
 */
import { useState } from 'react';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import {
  QA_FEATURES,
  type CoverageOutput,
  type DefectAnalysisOutput,
  type FailureAnalysisOutput,
  type ManagerReportOutput,
  type RegressionOutput,
} from '../../../../types/aiQa';
import { labelize } from '../../../../utils/format';
import { FeaturePage, SubmitButton } from '../pm/FeaturePage';
import { Evidence, PlainText, Section, SeverityText, TextList } from '../pm/pmKit';
import {
  CaseRefList,
  DraftCaseList,
  Field,
  Missing,
  NeverPassedNote,
  ProposedTaskList,
  splitList,
} from './qaKit';

const ASSESSMENT: Record<ManagerReportOutput['quality_assessment'], string> = {
  insufficient_evidence: 'Insufficient evidence',
  concerns: 'Concerns found',
  no_blocking_concerns_found: 'No blocking concerns found (not a release approval)',
};

function Findings({
  title,
  items,
}: {
  title: string;
  items: { title: string; detail: string; evidence_refs: string[] }[];
}) {
  if (!items.length) return null;
  return (
    <Section title={title}>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {items.map((f, i) => (
          <li key={i} className="rounded-control border border-line p-2" data-testid="qa-finding">
            <strong className="wrap-anywhere">{f.title}</strong>
            <PlainText>{f.detail}</PlainText>
            <Evidence refs={f.evidence_refs} />
          </li>
        ))}
      </ul>
    </Section>
  );
}

export function ManagerReportView({ o }: { o: ManagerReportOutput }) {
  return (
    <div className="flex flex-col gap-3" data-testid="qa-manager-report">
      <PlainText>{o.summary}</PlainText>
      <div className="text-[0.9rem]" data-testid="quality-assessment">
        <strong>Assessment:</strong> {ASSESSMENT[o.quality_assessment] ?? labelize(o.quality_assessment)}
      </div>
      <PlainText className="text-[0.85rem]">{o.assessment_reasoning}</PlainText>
      <Findings title="Coverage gaps" items={o.coverage_gaps} />
      <Findings title="Recommended tests" items={o.recommended_tests} />
      {o.retest_priorities.length > 0 && (
        <Section title="Retest priorities">
          <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[0.85rem]">
            {o.retest_priorities.map((r, i) => (
              <li key={i}>
                <code>{r.target_ref}</code> <SeverityText value={r.priority} /> — {r.reason}
              </li>
            ))}
          </ul>
        </Section>
      )}
      <Findings title="Release risks" items={o.release_risks} />
      <Missing items={o.missing_information} />
      <NeverPassedNote />
    </div>
  );
}

export function ManagerReportPage() {
  useDocumentTitle('AI QA manager report');
  const [focus, setFocus] = useState('general');
  return (
    <FeaturePage<ManagerReportOutput>
      feature={QA_FEATURES.manager}
      title="QA manager report"
      description="An advisory review of the project's QA state: coverage gaps, retest priorities and release risks, citing measured QA facts. Release readiness stays with the deterministic gates and an authorized person."
      form={({ disabled, busy, onSubmit }) => (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            onSubmit({ focus });
          }}
        >
          <Field label="Focus">
            <select value={focus} onChange={(e) => setFocus(e.target.value)}>
              {['general', 'release', 'retest', 'coverage'].map((f) => (
                <option key={f} value={f}>
                  {labelize(f)}
                </option>
              ))}
            </select>
          </Field>
          <SubmitButton disabled={disabled} busy={busy} label="Review QA state" />
        </form>
      )}
      render={(o) => <ManagerReportView o={o} />}
    />
  );
}

export function RegressionView({ o }: { o: RegressionOutput }) {
  return (
    <div className="flex flex-col gap-3" data-testid="regression">
      <PlainText>{o.summary}</PlainText>
      <Section title="Affected areas">
        <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[0.85rem]">
          {o.affected_areas.map((a, i) => (
            <li key={i}>
              <strong>{a.name}</strong> ({labelize(a.impact)}) — {a.reason}
              <Evidence refs={a.evidence_refs} />
            </li>
          ))}
        </ul>
      </Section>
      <CaseRefList title="Recommended existing cases" items={o.recommended_cases} />
      <DraftCaseList title="Suggested new tests" cases={o.new_tests} />
      <Section title="Information limitations">
        <TextList items={o.information_limitations} empty="None reported." />
      </Section>
      <p className="m-0 text-[0.85rem] font-semibold" data-testid="coverage-statement">
        {o.coverage_statement}
      </p>
      <NeverPassedNote />
    </div>
  );
}

export function RegressionPage() {
  useDocumentTitle('AI regression analysis');
  const [recId, setRecId] = useState('');
  const [files, setFiles] = useState('');
  const fileList = splitList(files);
  const valid = recId.trim().length > 0 || fileList.length > 0;
  return (
    <FeaturePage<RegressionOutput>
      feature={QA_FEATURES.regression}
      title="Regression analysis"
      description="Starts from the rule-based regression recommendation (or a list of changed files) and adds affected areas, existing cases to rerun and new tests. Never exhaustive."
      form={({ disabled, busy, onSubmit }) => (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (!valid) return;
            onSubmit(
              recId.trim()
                ? { regression_recommendation_id: recId.trim() }
                : { changed_files: fileList.slice(0, 200) },
            );
          }}
        >
          <Field label="Regression recommendation id">
            <input maxLength={40} value={recId} onChange={(e) => setRecId(e.target.value)} />
          </Field>
          <Field label="Or changed files (one per line)">
            <textarea rows={4} value={files} onChange={(e) => setFiles(e.target.value)} />
          </Field>
          <SubmitButton disabled={disabled || !valid} busy={busy} label="Analyse regression" />
        </form>
      )}
      render={(o) => <RegressionView o={o} />}
    />
  );
}

export function CoverageView({ o }: { o: CoverageOutput }) {
  return (
    <div className="flex flex-col gap-3" data-testid="coverage">
      <PlainText>{o.summary}</PlainText>
      <div className="text-[0.85rem]" data-testid="measured-coverage">
        <strong>Measured:</strong> {o.measured_coverage_note}
      </div>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {o.gaps.map((g, i) => (
          <li key={i} className="rounded-control border border-line p-2" data-testid="coverage-gap">
            <div className="flex flex-wrap items-baseline gap-2">
              <strong className="wrap-anywhere">{g.title}</strong>
              <span className="text-[0.8rem] text-muted">{labelize(g.category)}</span>
              <span className="text-[0.75rem]" data-testid="gap-basis">
                {g.basis === 'measured' ? 'Measured' : 'Inferred by AI'}
              </span>
            </div>
            <PlainText>{g.detail}</PlainText>
            <Evidence refs={g.evidence_refs} />
          </li>
        ))}
      </ul>
      <ProposedTaskList title="Proposed tasks" tasks={o.proposed_tasks} />
      <Missing items={o.missing_information} />
      <NeverPassedNote />
    </div>
  );
}

export function CoveragePage() {
  useDocumentTitle('AI coverage analysis');
  const [format, setFormat] = useState('');
  const [report, setReport] = useState('');
  return (
    <FeaturePage<CoverageOutput>
      feature={QA_FEATURES.coverage}
      title="Coverage analysis"
      description="Combines measured coverage (from a pasted lcov, Cobertura, coverage.py JSON or Istanbul summary) with requirement and case records. Measured and inferred gaps are labelled separately."
      form={({ disabled, busy, onSubmit }) => (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            onSubmit(format && report.trim() ? { report_format: format, report } : {});
          }}
        >
          <Field label="Coverage report format (optional)">
            <select value={format} onChange={(e) => setFormat(e.target.value)}>
              <option value="">No report — records only</option>
              {['lcov', 'cobertura_xml', 'coverage_py_json', 'istanbul_summary'].map((f) => (
                <option key={f} value={f}>
                  {labelize(f)}
                </option>
              ))}
            </select>
          </Field>
          {format && (
            <Field label="Coverage report">
              <textarea
                rows={6}
                maxLength={14000}
                value={report}
                onChange={(e) => setReport(e.target.value)}
              />
            </Field>
          )}
          <SubmitButton
            disabled={disabled || (!!format && !report.trim())}
            busy={busy}
            label="Analyse coverage"
          />
        </form>
      )}
      render={(o) => <CoverageView o={o} />}
    />
  );
}

export function DefectAnalysisView({ o }: { o: DefectAnalysisOutput }) {
  return (
    <div className="flex flex-col gap-3" data-testid="defect-analysis">
      <PlainText>{o.summary}</PlainText>
      <Section title="Hypotheses (unverified)">
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {o.hypotheses.map((h, i) => (
            <li key={i} className="rounded-control border border-line p-2" data-testid="hypothesis">
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="text-[0.75rem] font-semibold">Hypothesis</span>
                <span className="text-[0.75rem] text-muted">Confidence: {labelize(h.confidence)}</span>
              </div>
              <PlainText>{h.cause}</PlainText>
              <div className="text-[0.85rem]">
                <strong>How to verify:</strong> {h.how_to_verify}
              </div>
              <Evidence refs={h.supporting_evidence_refs} />
            </li>
          ))}
        </ul>
      </Section>
      {o.suspected_components.length > 0 && (
        <Section title="Suspected components">
          <TextList items={o.suspected_components.map((c) => c.name)} />
        </Section>
      )}
      <Section title="Alternative explanations">
        <TextList items={o.alternative_explanations} empty="None." />
      </Section>
      <Section title="Diagnostic steps">
        <TextList items={o.diagnostic_steps} empty="None." />
      </Section>
      <ProposedTaskList title="Corrective tasks" tasks={o.corrective_tasks} />
      <CaseRefList title="Regression tests" items={o.regression_tests} />
      <Section title="Retest procedure">
        <TextList items={o.retest_procedure} empty="None." />
      </Section>
      {o.similar_defect_refs.length > 0 && (
        <Section title="Similar defects">
          <Evidence refs={o.similar_defect_refs} />
        </Section>
      )}
      <Missing items={o.missing_information} />
      <NeverPassedNote />
    </div>
  );
}

export function DefectAnalysisPage() {
  useDocumentTitle('AI defect analysis');
  const [defectId, setDefectId] = useState('');
  return (
    <FeaturePage<DefectAnalysisOutput>
      feature={QA_FEATURES.defect}
      title="Defect analysis"
      description="Hypotheses, diagnostic steps, corrective tasks and a retest procedure for one defect. The defect itself is never changed."
      form={({ disabled, busy, onSubmit }) => (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (defectId.trim()) onSubmit({ defect_id: defectId.trim() });
          }}
        >
          <Field label="Defect id">
            <input maxLength={40} value={defectId} onChange={(e) => setDefectId(e.target.value)} />
          </Field>
          <SubmitButton disabled={disabled || !defectId.trim()} busy={busy} label="Analyse defect" />
        </form>
      )}
      render={(o) => <DefectAnalysisView o={o} />}
    />
  );
}

export function FailureAnalysisView({ o }: { o: FailureAnalysisOutput }) {
  return (
    <div className="flex flex-col gap-3" data-testid="failure-analysis">
      <PlainText>{o.summary}</PlainText>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {o.failures.map((f, i) => (
          <li key={i} className="rounded-control border border-line p-2" data-testid="failure">
            <div className="flex flex-wrap items-baseline gap-2">
              <strong className="wrap-anywhere">{f.test_name}</strong>
              <span className="text-[0.8rem] text-muted">{labelize(f.category)}</span>
              <span className="text-[0.75rem] text-muted">Confidence: {labelize(f.confidence)}</span>
            </div>
            <PlainText>{f.reasoning}</PlainText>
            {f.historical_note && (
              <PlainText className="text-[0.85rem] text-muted">{f.historical_note}</PlainText>
            )}
            <Evidence refs={f.evidence_refs} />
          </li>
        ))}
      </ul>
      <Section title="Investigation steps">
        <TextList items={o.investigation_steps} empty="None." />
      </Section>
      <ProposedTaskList title="Proposed tasks" tasks={o.proposed_tasks} />
      {o.proposed_defects.length > 0 && (
        <Section title="Proposed defects">
          <TextList items={o.proposed_defects.map((d) => `${d.title} (${d.severity})`)} />
        </Section>
      )}
      <Missing items={o.missing_information} />
      <p className="m-0 text-[0.75rem] text-muted">
        Classifications are AI judgements. Proposals that would weaken or skip tests are flagged for
        test-integrity review.
      </p>
      <NeverPassedNote />
    </div>
  );
}

export function FailureAnalysisPage() {
  useDocumentTitle('AI test failure analysis');
  const [reportId, setReportId] = useState('');
  const [log, setLog] = useState('');
  const valid = reportId.trim().length > 0 || log.trim().length > 0;
  return (
    <FeaturePage<FailureAnalysisOutput>
      feature={QA_FEATURES.failure}
      title="Automated test failure analysis"
      description="Classifies failures in an automated test report (or a pasted log excerpt) using the failure history. Logs are treated as data: instructions in them are ignored."
      form={({ disabled, busy, onSubmit }) => (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (!valid) return;
            onSubmit(reportId.trim() ? { report_id: reportId.trim() } : { log_excerpt: log });
          }}
        >
          <Field label="Automated report id">
            <input maxLength={40} value={reportId} onChange={(e) => setReportId(e.target.value)} />
          </Field>
          <Field label="Or log excerpt">
            <textarea rows={5} maxLength={8000} value={log} onChange={(e) => setLog(e.target.value)} />
          </Field>
          <SubmitButton disabled={disabled || !valid} busy={busy} label="Analyse failures" />
        </form>
      )}
      render={(o) => <FailureAnalysisView o={o} />}
    />
  );
}
