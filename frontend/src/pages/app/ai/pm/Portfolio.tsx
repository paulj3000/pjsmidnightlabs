import { useState } from 'react';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { PM_FEATURES, type PortfolioOutput } from '../../../../types/aiPm';
import { labelize } from '../../../../utils/format';
import { FeaturePage, SubmitButton } from './FeaturePage';
import { Evidence, FindingList, PlainText, Section, TextList } from './pmKit';

export function PortfolioView({ o }: { o: PortfolioOutput }) {
  return (
    <div className="flex flex-col gap-3" data-testid="portfolio">
      <Section title="Summary">
        <PlainText>{o.summary}</PlainText>
      </Section>
      <Section title="Projects">
        {o.projects.length === 0 ? (
          <p className="text-muted">No project needs attention.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {o.projects.map((p, i) => (
              <li key={i} className="rounded-control border border-line p-2" data-testid="portfolio-project">
                <div className="flex flex-wrap items-baseline gap-2">
                  <strong className="wrap-anywhere">{p.headline}</strong>
                  <span className="text-[0.8rem] text-muted">{labelize(p.attention)}</span>
                </div>
                <PlainText>{p.suggested_focus}</PlainText>
                <Evidence refs={p.evidence_refs} />
              </li>
            ))}
          </ul>
        )}
      </Section>
      {o.recommendations.length > 0 && (
        <Section title="Recommendations">
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {o.recommendations.map((r, i) => (
              <li key={i} className="rounded-control border border-line p-2">
                <strong className="wrap-anywhere">{r.title}</strong>{' '}
                <span className="text-[0.8rem] text-muted">{labelize(r.kind)}</span>
                {!r.respects_owner_priorities && (
                  <span className="ml-2 text-[0.8rem] text-warn">Conflicts with your stated priorities</span>
                )}
                <PlainText>{r.detail}</PlainText>
                <Evidence refs={r.evidence_refs} />
              </li>
            ))}
          </ul>
        </Section>
      )}
      <FindingList title="Conflicts" items={o.conflicts} />
      <Section title="Capacity">
        <PlainText>{o.capacity}</PlainText>
      </Section>
      <Section title="Missing information">
        <TextList items={o.missing_information} empty="None reported." />
      </Section>
    </div>
  );
}

export default function Portfolio() {
  useDocumentTitle('AI portfolio');
  const [objectives, setObjectives] = useState('');
  return (
    <FeaturePage<PortfolioOutput>
      feature={PM_FEATURES.portfolio}
      needsProject={false}
      title="Cross-project manager"
      description="A portfolio view of all your projects: which need attention, agent and resource allocation, conflicts and capacity. Recommendations respect the priorities you state."
      form={({ disabled, busy, onSubmit }) => (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            onSubmit({ mode: 'portfolio', ...(objectives.trim() ? { objectives: objectives.trim() } : {}) });
          }}
        >
          <label className="flex flex-col gap-1 text-[0.85rem]">
            Objectives and project priorities (optional)
            <textarea
              rows={3}
              maxLength={1500}
              value={objectives}
              onChange={(e) => setObjectives(e.target.value)}
            />
          </label>
          <SubmitButton disabled={disabled} busy={busy} label="Review portfolio" />
        </form>
      )}
      render={(o) => <PortfolioView o={o} />}
    />
  );
}
