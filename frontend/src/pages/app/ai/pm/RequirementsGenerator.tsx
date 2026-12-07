import { useState } from 'react';
import { Link } from 'react-router';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { PM_FEATURES, type RequirementsOutput } from '../../../../types/aiPm';
import { labelize } from '../../../../utils/format';
import { FeaturePage, SubmitButton } from './FeaturePage';
import { Evidence, PlainText, Section, TextList } from './pmKit';

export function GeneratedRequirements({ o }: { o: RequirementsOutput }) {
  return (
    <div className="flex flex-col gap-3" data-testid="generated-requirements">
      <PlainText>{o.summary}</PlainText>
      <p className="m-0 text-[0.85rem]">
        These are proposals, not approved requirements. Review and edit them in the{' '}
        <Link to="/ai/recommendations">Recommendation Center</Link> before anything is saved.
      </p>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {o.requirements.map((r) => (
          <li
            key={r.key}
            className="rounded-control border border-line p-2"
            data-testid="generated-requirement"
          >
            <div className="flex flex-wrap items-baseline gap-2">
              <code>{r.key}</code>
              <strong className="wrap-anywhere">{r.title}</strong>
              <span className="text-[0.8rem] text-muted">
                {labelize(r.type)} · {labelize(r.priority)}
              </span>
            </div>
            <PlainText>{r.description}</PlainText>
            <TextList items={r.acceptance_criteria} />
            <Evidence refs={r.evidence_refs} />
          </li>
        ))}
      </ul>
      <Section title="Dependencies">
        <TextList items={o.dependencies} empty="None." />
      </Section>
      <Section title="Risks">
        <TextList items={o.risks} empty="None." />
      </Section>
      <Section title="Assumptions">
        <TextList items={o.assumptions} empty="None." />
      </Section>
      <Section title="Open questions">
        <TextList items={o.open_questions} empty="None." />
      </Section>
    </div>
  );
}

export default function RequirementsGenerator() {
  useDocumentTitle('AI requirements generator');
  const [description, setDescription] = useState('');
  const valid = description.trim().length >= 10;
  return (
    <FeaturePage<RequirementsOutput>
      feature={PM_FEATURES.requirements}
      title="Requirements generator"
      description="Describe a feature in your own words; the AI drafts business, functional, nonfunctional, technical, security, accessibility and performance requirements with acceptance criteria."
      form={({ disabled, busy, onSubmit }) => (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (valid) onSubmit({ description: description.trim() });
          }}
        >
          <label className="flex flex-col gap-1 text-[0.85rem]">
            Feature description
            <textarea
              rows={6}
              maxLength={8000}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </label>
          <SubmitButton disabled={disabled || !valid} busy={busy} label="Generate requirements" />
        </form>
      )}
      render={(o) => <GeneratedRequirements o={o} />}
    />
  );
}
