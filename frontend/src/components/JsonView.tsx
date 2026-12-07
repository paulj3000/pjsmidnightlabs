import { useState } from 'react';
import type { JsonValue } from '../types/api';
import { formatScalar, isContainer, labelize } from '../utils/format';

/**
 * Renders arbitrary JSON safely. Every value is emitted as a React text node,
 * so submitted HTML/JavaScript is displayed literally and never executed.
 */
export function JsonNode({
  name,
  value,
  depth = 0,
  defaultOpenDepth = 1,
}: {
  name?: string;
  value: JsonValue;
  depth?: number;
  defaultOpenDepth?: number;
}) {
  const [open, setOpen] = useState(depth < defaultOpenDepth);
  if (!isContainer(value)) {
    return (
      <div className="json-row">
        {name !== undefined && <span className="json-key">{name}: </span>}
        <span className={`json-value json-${value === null ? 'null' : typeof value}`}>
          {typeof value === 'string' ? `"${value}"` : formatScalar(value)}
        </span>
      </div>
    );
  }
  const entries: [string, JsonValue][] = Array.isArray(value)
    ? value.map((v, i) => [String(i), v])
    : Object.entries(value);
  const summary = Array.isArray(value) ? `[${value.length}]` : `{${entries.length}}`;
  return (
    <div className="json-row">
      <button type="button" className="json-toggle" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span aria-hidden="true">{open ? '▾' : '▸'}</span>
        {name !== undefined && <span className="json-key">{name}</span>}
        <span className="muted"> {summary}</span>
      </button>
      {open && (
        <div className="json-children">
          {entries.length === 0 ? (
            <span className="muted">empty</span>
          ) : (
            entries.map(([k, v]) => (
              <JsonNode key={k} name={k} value={v} depth={depth + 1} defaultOpenDepth={defaultOpenDepth} />
            ))
          )}
        </div>
      )}
    </div>
  );
}

/**
 * Human-friendly view of an optional data object: scalar fields become a
 * labelled list (e.g. `steps` -> "Steps: 107"), nested objects/arrays are
 * expandable. New fields appear automatically – no code changes needed.
 */
export function DataSummary({ data }: { data: { [key: string]: JsonValue } }) {
  const entries = Object.entries(data);
  if (entries.length === 0) return <span className="muted">No data</span>;
  return (
    <dl className="data-summary">
      {entries.map(([key, value]) => (
        <div className="data-item" key={key}>
          <dt title={key}>{labelize(key)}</dt>
          <dd>
            {isContainer(value) ? (
              <JsonNode value={value} defaultOpenDepth={0} />
            ) : (
              <span className={`json-value json-${value === null ? 'null' : typeof value}`}>
                {formatScalar(value)}
              </span>
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export function RawJson({ value }: { value: unknown }) {
  return <pre className="raw-json">{JSON.stringify(value, null, 2)}</pre>;
}
