import { useEffect } from 'react';
import { useLocation } from 'react-router';
import { GitHubAppValues } from '../../../components/GitHubAppValues';
import { Markdown } from '../../../components/Markdown';
import { config } from '../../../config';
import { headings } from '../../../utils/markdown';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
// The help page is the repository document itself (single source of truth), bundled at build time.
import setupGuide from '../../../../../docs/github/github-app-setup.md?raw';

const LINKS = { 'github-app-setup.md': '/docs/github-integration' };

export default function GitHubIntegration() {
  useDocumentTitle('GitHub integration · Docs');
  const toc = headings(setupGuide);
  const { hash } = useLocation();
  // The page is lazy-loaded, so the browser's own jump to #section happens before the heading exists.
  useEffect(() => {
    if (hash) document.getElementById(decodeURIComponent(hash.slice(1)))?.scrollIntoView();
  }, [hash]);
  return (
    <article className="max-w-[900px] [&_h2]:mt-10 [&_h3]:mt-6 [&_li]:mb-1">
      <h1>GitHub integration</h1>
      <p className="text-[1.05rem] text-muted">
        How the platform owner registers and configures the read-only GitHub App that powers the GitHub pages,
        pull request status and agent correlation.
      </p>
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
      <GitHubAppValues apiUrl={config.apiUrl} origin={window.location.origin} />
      <Markdown source={setupGuide} linkMap={LINKS} skipTitle />
    </article>
  );
}
