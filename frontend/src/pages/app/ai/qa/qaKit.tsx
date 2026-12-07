/**
 * Shared pieces of the AI QA Manager pages (v0.7, PML04). AI output is untrusted: every string is a React text node
 * (no HTML or Markdown). AI-generated test cases are drafts that were never executed: they are labelled so and no
 * AI result is ever shown as a passed test.
 */
import { useApi } from '../../../../services/ApiContext';
import type { AiQaApi } from '../../../../services/aiQaApi';
import type { AiTestCase, CaseRef, ProposedTask } from '../../../../types/aiQa';
import { labelize } from '../../../../utils/format';
import { Evidence, PlainText, Section, SeverityText, TextList } from '../pm/pmKit';

/** The QA endpoints of the AI API, or null when this site has no AI API. */
// eslint-disable-next-line react-refresh/only-export-components
export function useQaApi(): AiQaApi | null {
  const api = useApi();
  return api.ai?.configured ? api.ai.qa : null;
}

export function NeverPassedNote() {
  return (
    <p className="m-0 text-[0.75rem] text-muted" data-testid="never-passed">
      AI output is advisory. It never records a test as passed: only an executed run or a CI report does.
      Proposed changes go to the Recommendation Center as drafts for your review.
    </p>
  );
}

export function DraftCaseList({ title, cases }: { title: string; cases: AiTestCase[] }) {
  return (
    <Section title={title}>
      {cases.length === 0 ? (
        <p className="m-0 text-muted">None proposed.</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {cases.map((c, i) => (
            <li
              key={`${c.key}-${i}`}
              className="rounded-control border border-line p-2"
              data-testid="ai-case"
            >
              <div className="flex flex-wrap items-baseline gap-2">
                <strong className="wrap-anywhere">{c.title}</strong>
                <SeverityText value={c.priority} />
                <span className="text-[0.8rem] text-muted">{labelize(c.test_type)}</span>
                <span
                  className="rounded-control border border-line px-1.5 text-[0.75rem]"
                  data-testid="draft"
                >
                  Draft · not executed
                </span>
                {c.duplicate_of && (
                  <span className="text-[0.75rem] text-warn" data-testid="duplicate">
                    Possible duplicate of <code>{c.duplicate_of}</code>
                  </span>
                )}
              </div>
              <PlainText>{c.description}</PlainText>
              {c.preconditions && (
                <div className="text-[0.85rem]">
                  <strong>Preconditions:</strong> {c.preconditions}
                </div>
              )}
              <ol className="m-0 flex flex-col gap-1 pl-5 text-[0.85rem]">
                {c.steps.map((s, j) => (
                  <li key={j} className="wrap-anywhere">
                    {s.instruction} — <span className="text-muted">expected: {s.expected_result}</span>
                  </li>
                ))}
              </ol>
              <div className="text-[0.85rem]">
                <strong>Expected result:</strong> {c.expected_result}
              </div>
              <Evidence
                refs={[
                  ...c.requirement_refs,
                  ...c.evidence_refs.filter((r) => !c.requirement_refs.includes(r)),
                ]}
              />
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

export function CaseRefList({ title, items }: { title: string; items: (CaseRef & { impact?: string })[] }) {
  if (!items.length) return null;
  return (
    <Section title={title}>
      <ul className="m-0 flex list-none flex-col gap-1 p-0">
        {items.map((r, i) => (
          <li key={i} className="text-[0.85rem]" data-testid="case-ref">
            <code className="wrap-anywhere">{r.case_ref}</code>
            {r.impact ? ` (${labelize(r.impact)})` : ''} — {r.reason}
            <Evidence refs={r.evidence_refs} />
          </li>
        ))}
      </ul>
    </Section>
  );
}

export function ProposedTaskList({ title, tasks }: { title: string; tasks: ProposedTask[] }) {
  if (!tasks.length) return null;
  return (
    <Section title={title}>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {tasks.map((t, i) => (
          <li key={i} className="rounded-control border border-line p-2" data-testid="proposed-task">
            <div className="flex flex-wrap items-baseline gap-2">
              <strong className="wrap-anywhere">{t.title}</strong>
              <SeverityText value={t.priority} />
              <span className="text-[0.75rem] text-muted">Proposed — needs approval</span>
            </div>
            <PlainText>{t.description}</PlainText>
            <Evidence refs={t.evidence_refs} />
          </li>
        ))}
      </ul>
    </Section>
  );
}

export function Missing({ items }: { items: string[] }) {
  if (!items.length) return null;
  return (
    <Section title="Missing information">
      <TextList items={items} />
    </Section>
  );
}

/** Splits a comma/line separated field into trimmed values. */
// eslint-disable-next-line react-refresh/only-export-components
export function splitList(value: string): string[] {
  return value
    .split(/[\n,]/)
    .map((v) => v.trim())
    .filter(Boolean);
}

export function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="flex flex-col gap-1 text-[0.85rem]">
      {label}
      {children}
    </label>
  );
}
