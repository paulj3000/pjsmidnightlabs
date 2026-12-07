import { useState } from 'react';
import type { JsonValue } from '../types/api';
import { formatScalar, isContainer, labelize } from '../utils/format';

type Scalar = string | number | boolean | null;

const VALUE_CLASS: Record<string, string> = {
  string: 'text-json-string wrap-anywhere',
  number: 'text-json-number',
  boolean: 'text-teal',
  null: 'text-muted italic',
};

/** Tailwind colour classes for a JSON scalar (syntax highlighting in the tree view). */
function valueClass(value: Scalar): string {
  return VALUE_CLASS[value === null ? 'null' : typeof value] ?? '';
}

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
      <div className="font-mono text-[0.82rem]">
        {name !== undefined && <span className="text-accent">{name}: </span>}
        <span className={valueClass(value)}>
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
    <div className="font-mono text-[0.82rem]">
      <button
        type="button"
        className="cursor-pointer border-none bg-transparent p-0 text-ink"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <span aria-hidden="true">{open ? '▾' : '▸'}</span>
        {name !== undefined && <span className="text-accent">{name}</span>}
        <span className="text-muted"> {summary}</span>
      </button>
      {open && (
        <div className="ml-[0.3rem] border-l border-dashed border-line-strong pl-[1.1rem]">
          {entries.length === 0 ? (
            <span className="text-muted">empty</span>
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
  if (entries.length === 0) return <span className="text-muted">No data</span>;
  return (
    <dl className="m-0 grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-x-5 gap-y-1.5">
      {entries.map(([key, value]) => (
        <div
          className="flex min-w-0 gap-2 text-[0.88rem] [&_dt]:flex-none [&_dt]:text-muted [&_dt]:after:content-[':'] [&_dd]:m-0 [&_dd]:min-w-0 [&_dd]:wrap-anywhere"
          key={key}
        >
          <dt title={key}>{labelize(key)}</dt>
          <dd>
            {isContainer(value) ? (
              <JsonNode value={value} defaultOpenDepth={0} />
            ) : (
              <span className={typeof value === 'string' ? 'text-ink wrap-anywhere' : valueClass(value)}>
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
  return (
    <pre className="code-block max-h-[420px] whitespace-pre-wrap! wrap-anywhere">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}
