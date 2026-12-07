import { useClipboard } from '../hooks/useClipboard';

export function CopyButton({
  text,
  label = 'Copy',
  className = '',
}: {
  text: string;
  label?: string;
  className?: string;
}) {
  const { copied, copy } = useClipboard();
  return (
    <button
      type="button"
      className={`btn btn-ghost btn-sm ${className}`}
      onClick={() => void copy(text)}
      aria-live="polite"
    >
      {copied ? 'Copied ✓' : label}
    </button>
  );
}
