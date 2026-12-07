import { useState } from 'react';
import { CopyButton } from './CopyButton';
import { examples } from './examples';

export function IntegrationExamples({ reportUrl }: { reportUrl: string }) {
  const list = examples(reportUrl);
  const [active, setActive] = useState(list[0].id);
  const current = list.find((e) => e.id === active) ?? list[0];
  return (
    <div className="mt-3">
      <div role="tablist" aria-label="Code examples" className="flex flex-wrap gap-1 border-b border-line">
        {list.map((e) => (
          <button
            key={e.id}
            role="tab"
            type="button"
            id={`tab-${e.id}`}
            aria-selected={e.id === active}
            aria-controls={`panel-${e.id}`}
            className={`-mb-px cursor-pointer border-b-2 bg-transparent px-[0.8rem] py-2 ${
              e.id === active ? 'border-accent text-ink' : 'border-transparent text-muted hover:text-ink'
            }`}
            onClick={() => setActive(e.id)}
          >
            {e.label}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`panel-${current.id}`} aria-labelledby={`tab-${current.id}`} className="pt-3">
        <div className="flex justify-end">
          <CopyButton text={current.code} label="Copy code" />
        </div>
        <pre className="code-block">{current.code}</pre>
      </div>
    </div>
  );
}
