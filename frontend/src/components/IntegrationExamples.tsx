import { useState } from 'react';
import { CopyButton } from './CopyButton';
import { examples } from './examples';

export function IntegrationExamples({ reportUrl }: { reportUrl: string }) {
  const list = examples(reportUrl);
  const [active, setActive] = useState(list[0].id);
  const current = list.find((e) => e.id === active) ?? list[0];
  return (
    <div className="tabs">
      <div role="tablist" aria-label="Code examples" className="tab-list">
        {list.map((e) => (
          <button
            key={e.id}
            role="tab"
            type="button"
            id={`tab-${e.id}`}
            aria-selected={e.id === active}
            aria-controls={`panel-${e.id}`}
            className={e.id === active ? 'tab active' : 'tab'}
            onClick={() => setActive(e.id)}
          >
            {e.label}
          </button>
        ))}
      </div>
      <div
        role="tabpanel"
        id={`panel-${current.id}`}
        aria-labelledby={`tab-${current.id}`}
        className="tab-panel"
      >
        <div className="code-toolbar">
          <CopyButton text={current.code} label="Copy code" />
        </div>
        <pre className="code-block">{current.code}</pre>
      </div>
    </div>
  );
}
