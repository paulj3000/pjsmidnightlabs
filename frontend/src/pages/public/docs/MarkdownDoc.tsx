import { useEffect } from 'react';
import { useLocation } from 'react-router';
import { Markdown } from '../../../components/Markdown';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { headings } from '../../../utils/markdown';

export interface MarkdownDocProps {
  /** The repository document (Markdown). Its own `# Title` is replaced by `title`. */
  source: string;
  title: string;
  description?: string;
  /** Relative document links (e.g. `defects.md`) mapped to help-page routes. */
  linkMap?: Record<string, string>;
}

/** A help page rendered from a repository Markdown document, with a table of contents of its sections. */
export function MarkdownDoc({ source, title, description, linkMap }: MarkdownDocProps) {
  useDocumentTitle(`${title} · Docs`);
  const toc = headings(source);
  const { hash } = useLocation();
  // Pages are lazy-loaded, so the browser's own jump to #section happens before the heading exists.
  useEffect(() => {
    if (hash) document.getElementById(decodeURIComponent(hash.slice(1)))?.scrollIntoView();
  }, [hash, source]);
  return (
    <article className="max-w-[900px] [&_h2]:mt-10 [&_h3]:mt-6 [&_li]:mb-1">
      <h1>{title}</h1>
      {description && <p className="text-[1.05rem] text-muted">{description}</p>}
      {toc.length > 1 && (
        <nav aria-label="On this page" className="my-6 rounded-card border border-line bg-elev p-4">
          <p className="mt-0 mb-2 font-semibold">On this page</p>
          <ul className="m-0 list-none columns-1 p-0 sm:columns-2">
            {toc.map((h) => (
              <li key={h.id} className="mb-1">
                <a href={`#${h.id}`}>{h.text}</a>
              </li>
            ))}
          </ul>
        </nav>
      )}
      <Markdown source={source} linkMap={linkMap} skipTitle />
    </article>
  );
}
