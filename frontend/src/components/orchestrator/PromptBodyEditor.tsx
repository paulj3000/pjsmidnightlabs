import { useId, useRef } from 'react';
import { PROMPT_VARIABLES } from './constants';

/**
 * Plain-text template body editor with a palette of the allowed `{{variables}}`. Clicking a variable
 * inserts its token at the cursor. Nothing is evaluated in the browser.
 */
export function PromptBodyEditor({
  value,
  onChange,
  label = 'Template body',
  rows = 14,
  disabled = false,
}: {
  value: string;
  onChange: (value: string) => void;
  label?: string;
  rows?: number;
  disabled?: boolean;
}) {
  const id = useId();
  const ref = useRef<HTMLTextAreaElement>(null);

  function insert(variable: string) {
    const token = `{{${variable}}}`;
    const el = ref.current;
    const start = el?.selectionStart ?? value.length;
    const end = el?.selectionEnd ?? value.length;
    const next = value.slice(0, start) + token + value.slice(end);
    onChange(next);
    requestAnimationFrame(() => {
      if (!el) return;
      el.focus();
      el.setSelectionRange(start + token.length, start + token.length);
    });
  }

  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <div role="group" aria-label="Insert variable" className="mb-2 flex flex-wrap gap-1.5">
        {PROMPT_VARIABLES.map((v) => (
          <button
            key={v}
            type="button"
            className="btn btn-secondary btn-sm font-mono"
            onClick={() => insert(v)}
            disabled={disabled}
            aria-label={`Insert {{${v}}}`}
          >
            {`{{${v}}}`}
          </button>
        ))}
      </div>
      <textarea
        id={id}
        ref={ref}
        rows={rows}
        className="font-mono"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={disabled}
        spellCheck={false}
        aria-describedby={`${id}-hint`}
      />
      <small id={`${id}-hint`} className="text-muted">
        Only the variables above are substituted. Task and external text is inserted inside a block marked as
        untrusted data; there are no expressions or includes.
      </small>
    </div>
  );
}
