import { Link } from 'react-router';
import { CopyButton } from '../../components/CopyButton';
import { IntegrationExamples } from '../../components/IntegrationExamples';
import { config } from '../../config';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';

export default function Integration() {
  useDocumentTitle('Integration');
  const url = config.reportApiUrl;
  return (
    <div className="mx-auto max-w-[1280px]">
      <div className="mb-5 flex flex-col items-start justify-between gap-4 sm:flex-row sm:flex-wrap">
        <div>
          <h1>Integration Instructions</h1>
          <p className="text-muted">Everything an application needs: one URL, one API key, one JSON body.</p>
        </div>
      </div>

      <section className="card">
        <h2>1. Your reporting endpoint</h2>
        <div className="my-3 flex flex-wrap items-center gap-2 [&_code]:px-[0.7rem] [&_code]:py-2 [&_code]:text-[0.9rem] [&_code]:select-all">
          <code data-testid="report-url">{url || 'Not configured (VITE_REPORT_API_URL)'}</code>
          {url && <CopyButton text={url} label="Copy URL" />}
        </div>
        <h2>2. An API key</h2>
        <p>
          Create one on the <Link to="/api-keys">API Keys</Link> page and store it as an environment variable:
        </p>
        <pre className="code-block">{`PML_API_URL=${url || 'https://your-api-endpoint/v1/report'}
PML_API_KEY=pml_live_...`}</pre>
        <h2>3. Report</h2>
        <p>
          Send <code>agent</code>, <code>message</code> and optional <code>data</code>. New agents appear
          automatically.
        </p>
        <IntegrationExamples reportUrl={url} />
      </section>

      <section className="card">
        <h2>Python Orchestrator</h2>
        <p>
          The <code>pjsmidnightlabs</code> Python SDK (in <code>sdk/python</code>) adds timeouts, retries with
          exponential backoff and jitter, an optional SQLite outbox and background publishing. Reporting
          failures never raise into your agent code. See <code>docs/orchestrator/integration-guide.md</code>{' '}
          in the repository for the exact changes to make in the Orchestrator.
        </p>
        <pre className="code-block">{`from pjsmidnightlabs import Reporter

reporter = Reporter(background=True, outbox_path="~/.pml/outbox.sqlite3")
reporter.report("LAI-15", "Agent started", {"project": "Learning Adventure Island"}, status="running")
...
reporter.close()  # flushes pending reports`}</pre>
      </section>

      <section className="card">
        <h2>Tips</h2>
        <ul>
          <li>
            Send <code>status</code> beside <code>data</code>, and put <code>project</code> in{' '}
            <code>data</code>, to enable dashboard filters.
          </li>
          <li>Use one key per machine or pipeline so you can rotate or revoke them independently.</li>
          <li>
            On <code>429</code> or <code>5xx</code>, retry with backoff. On <code>401</code>/<code>422</code>,
            fix the request — do not retry.
          </li>
          <li>Never embed API keys in browser code or commit them to Git.</li>
        </ul>
      </section>
    </div>
  );
}
