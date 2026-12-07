import { Fragment, type ReactNode } from 'react';
import { Link } from 'react-router';
import { parseBlocks, slugify, type Block } from '../utils/markdown';

/**
 * A small Markdown renderer for the help pages (headings, paragraphs, lists, tables, fenced code,
 * blockquotes, inline code, emphasis and links). It builds React elements only — no HTML from the
 * document is ever injected — so the output is safe by construction.
 */

export interface MarkdownProps {
  source: string;
  /** Maps relative document links (e.g. `other.md`) to app routes; unmapped relative links render as text. */
  linkMap?: Record<string, string>;
  /** Drop the first `# Title` (when the page renders its own heading). */
  skipTitle?: boolean;
}

const INLINE = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\[[^\]]+\]\([^)\s]+\))|(\*[^*\s][^*]*\*)/;

function renderInline(text: string, linkMap: Record<string, string>, key = 'i'): ReactNode[] {
  const out: ReactNode[] = [];
  let rest = text;
  let n = 0;
  while (rest) {
    const m = INLINE.exec(rest);
    if (!m) {
      out.push(rest);
      break;
    }
    if (m.index > 0) out.push(rest.slice(0, m.index));
    const token = m[0];
    const k = `${key}-${n++}`;
    if (m[1]) out.push(<code key={k}>{token.slice(1, -1)}</code>);
    else if (m[2]) out.push(<strong key={k}>{renderInline(token.slice(2, -2), linkMap, k)}</strong>);
    else if (m[4]) out.push(<em key={k}>{renderInline(token.slice(1, -1), linkMap, k)}</em>);
    else {
      const lm = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(token)!;
      out.push(<Fragment key={k}>{renderLink(lm[1], lm[2], linkMap, k)}</Fragment>);
    }
    rest = rest.slice(m.index + token.length);
  }
  return out;
}

function renderLink(label: string, href: string, linkMap: Record<string, string>, key: string): ReactNode {
  const children = renderInline(label, linkMap, key);
  if (href.startsWith('#')) return <a href={href}>{children}</a>;
  if (/^https:\/\//i.test(href)) {
    return (
      <a href={href} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    );
  }
  const [path, hash] = href.split('#');
  const mapped = linkMap[path];
  if (mapped) return <Link to={hash ? `${mapped}#${hash}` : mapped}>{children}</Link>;
  return <span>{children}</span>; // relative repository files are not served by the website
}

function renderBlock(b: Block, idx: number, linkMap: Record<string, string>): ReactNode {
  const key = `b${idx}`;
  switch (b.kind) {
    case 'heading': {
      const Tag = `h${Math.min(b.level, 6)}` as 'h1';
      return (
        <Tag key={key} id={slugify(b.text)} className="scroll-mt-20">
          {renderInline(b.text, linkMap, key)}
        </Tag>
      );
    }
    case 'paragraph':
      return <p key={key}>{renderInline(b.text, linkMap, key)}</p>;
    case 'quote':
      return (
        <blockquote key={key} className="my-4 border-l-4 border-accent/60 bg-elev px-4 py-3 text-muted">
          {renderInline(b.text, linkMap, key)}
        </blockquote>
      );
    case 'code':
      return (
        <pre key={key} className="code-block" data-lang={b.lang || undefined}>
          {b.text}
        </pre>
      );
    case 'table':
      return (
        <div key={key} className="my-4 overflow-x-auto">
          <table className="table">
            <thead>
              <tr>
                {b.header.map((c, j) => (
                  <th key={j}>{renderInline(c, linkMap, `${key}h${j}`)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {b.rows.map((r, ri) => (
                <tr key={ri}>
                  {r.map((c, j) => (
                    <td key={j}>{renderInline(c, linkMap, `${key}r${ri}c${j}`)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    case 'list': {
      const Tag = b.ordered ? 'ol' : 'ul';
      return (
        <Tag key={key} className={b.ordered ? 'list-decimal pl-6' : 'list-disc pl-6'}>
          {b.items.map((item, j) => {
            const inner = parseBlocks(item);
            const simple = inner.length === 1 && inner[0].kind === 'paragraph';
            return (
              <li key={j}>
                {simple
                  ? renderInline((inner[0] as { text: string }).text, linkMap, `${key}l${j}`)
                  : inner.map((ib, k) => renderBlock(ib, k, linkMap))}
              </li>
            );
          })}
        </Tag>
      );
    }
  }
}

export function Markdown({ source, linkMap = {}, skipTitle = false }: MarkdownProps) {
  let blocks = parseBlocks(source);
  if (skipTitle && blocks[0]?.kind === 'heading' && blocks[0].level === 1) blocks = blocks.slice(1);
  return (
    <div className="markdown [&_td_code]:wrap-anywhere [&_td_code]:whitespace-normal">
      {blocks.map((b, i) => renderBlock(b, i, linkMap))}
    </div>
  );
}
