interface Props {
  page: number;
  hasNext: boolean;
  onPrev: () => void;
  onNext: () => void;
  disabled?: boolean;
  summary?: string;
}

export function Pager({ page, hasNext, onPrev, onNext, disabled, summary }: Props) {
  return (
    <nav className="mt-4 flex items-center justify-between gap-2" aria-label="Pagination">
      <button
        type="button"
        className="btn btn-secondary btn-sm"
        onClick={onPrev}
        disabled={disabled || page <= 1}
      >
        ← Previous
      </button>
      <span className="text-muted">
        Page {page}
        {summary ? ` · ${summary}` : ''}
      </span>
      <button
        type="button"
        className="btn btn-secondary btn-sm"
        onClick={onNext}
        disabled={disabled || !hasNext}
      >
        Next →
      </button>
    </nav>
  );
}
