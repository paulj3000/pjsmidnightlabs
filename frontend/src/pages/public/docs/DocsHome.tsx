import { Link } from 'react-router';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';

const GUIDES = [
  {
    to: '/docs/integration',
    title: 'Integration',
    body: 'Send reports and heartbeats from any application, script or AI agent: the reporting API, fields, errors, examples and security.',
  },
  {
    to: '/docs/github-integration',
    title: 'GitHub integration',
    body: 'Register and configure the read-only GitHub App: permissions, webhook events, credentials, verification, rotation and revocation.',
  },
];

export default function DocsHome() {
  useDocumentTitle('Documentation');
  return (
    <article className="max-w-[900px]">
      <h1>Documentation</h1>
      <p className="text-[1.1rem] text-muted">
        Guides for connecting your agents and repositories to Pjs Midnight Labs.
      </p>
      <ul className="m-0 mt-6 grid list-none grid-cols-1 gap-4 p-0 sm:grid-cols-2">
        {GUIDES.map((g) => (
          <li key={g.to}>
            <Link
              to={g.to}
              className="block h-full rounded-card border border-line bg-card p-5 text-ink no-underline! hover:border-accent"
            >
              <h2 className="mt-0 text-[1.15rem]">{g.title} →</h2>
              <p className="mb-0 text-muted">{g.body}</p>
            </Link>
          </li>
        ))}
      </ul>
    </article>
  );
}
