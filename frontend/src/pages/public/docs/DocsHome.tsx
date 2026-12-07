import { Link } from 'react-router';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { QA_DOCS } from './qaDocs';
import {
  AI_DOCS,
  INTEGRATION_DOCS,
  ORCHESTRATOR_DOCS,
  PLATFORM_DOCS,
  TASK_DOCS,
  type MarkdownHelpDoc,
} from './workDocs';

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
        Guides for connecting your agents and repositories to Pjs Midnight Labs, managing tasks and
        requirements, integrating Trello and GitHub Issues, testing your releases with the QA Manager, and
        running approved development jobs on your own computers.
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
      <section aria-labelledby="docs-qa-heading" className="mt-10">
        <h2 id="docs-qa-heading">Quality Assurance</h2>
        <p className="text-muted">
          Plan and run tests, track defects with evidence, collect automated results from CI, and decide
          whether a release is ready.
        </p>
        <ul className="m-0 mt-4 grid list-none grid-cols-1 gap-3 p-0 sm:grid-cols-2">
          {QA_DOCS.map((d) => (
            <li key={d.path}>
              <Link
                to={`/docs/${d.path}`}
                className="block h-full rounded-card border border-line bg-card p-4 text-ink no-underline! hover:border-accent"
              >
                <h3 className="mt-0 text-[1rem]">{d.title} →</h3>
                <p className="mb-0 text-[0.9rem] text-muted">{d.description}</p>
              </Link>
            </li>
          ))}
        </ul>
      </section>
      <DocSection
        id="docs-tasks-heading"
        heading="Tasks and requirements"
        intro="Plan and track development work: tasks, the Kanban board, requirements with traceability, milestones, dependencies and corrective tasks from QA defects."
        docs={TASK_DOCS}
      />
      <DocSection
        id="docs-integrations-heading"
        heading="Integrations"
        intro="Connect Trello boards and GitHub issues to your tasks, with explicit field ownership, conflict resolution and writes disabled by default."
        docs={INTEGRATION_DOCS}
      />
      <DocSection
        id="docs-orchestration-heading"
        heading="Remote orchestration"
        intro="Run approved development jobs with AI coding agents on your own Linux, WSL or EC2 hosts through the outbound-only Orchestrator. Everything is off by default."
        docs={ORCHESTRATOR_DOCS}
      />
      <DocSection
        id="docs-ai-heading"
        heading="AI"
        intro="Optional AI analyses (off and advisory by default): the Command Center, the Recommendation Center, operating modes and agent coordination. AI only proposes; people decide."
        docs={AI_DOCS}
      />
      <DocSection
        id="docs-operations-heading"
        heading="Operations and releases"
        intro="Production readiness, deployment verification, optional email notifications, the consolidated owner QA checklist, owner decisions and the architecture review."
        docs={PLATFORM_DOCS}
      />
    </article>
  );
}

function DocSection({
  id,
  heading,
  intro,
  docs,
}: {
  id: string;
  heading: string;
  intro: string;
  docs: MarkdownHelpDoc[];
}) {
  return (
    <section aria-labelledby={id} className="mt-10">
      <h2 id={id}>{heading}</h2>
      <p className="text-muted">{intro}</p>
      <ul className="m-0 mt-4 grid list-none grid-cols-1 gap-3 p-0 sm:grid-cols-2">
        {docs.map((d) => (
          <li key={d.path}>
            <Link
              to={`/docs/${d.path}`}
              className="block h-full rounded-card border border-line bg-card p-4 text-ink no-underline! hover:border-accent"
            >
              <h3 className="mt-0 text-[1rem]">{d.title} →</h3>
              <p className="mb-0 text-[0.9rem] text-muted">{d.description}</p>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
