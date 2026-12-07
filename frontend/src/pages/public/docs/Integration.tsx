import { IntegrationExamples } from '../../../components/IntegrationExamples';
import { config } from '../../../config';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';

const ERRORS: [string, string, string][] = [
  ['202', 'accepted', 'The report was queued. The response contains message_id.'],
  ['400', 'invalid_json', 'The body is not valid JSON (or the Idempotency-Key header is invalid).'],
  ['401', 'missing_api_key / invalid_api_key', 'No key, an unknown key, or a wrong secret. Do not retry.'],
  ['401', 'api_key_revoked / api_key_expired', 'The key was revoked or has expired. Create or rotate a key.'],
  ['403', 'account_suspended', 'The account that owns the key is not active.'],
  ['413', 'payload_too_large', 'The request body exceeds 32 KiB.'],
  ['415', 'unsupported_media_type', 'Content-Type must be application/json.'],
  [
    '422',
    'validation_error',
    'A field is missing, too long, or data is too deeply nested. See error.details.',
  ],
  ['429', 'rate_limited / quota_exceeded', 'Slow down. Honour the Retry-After header.'],
  ['503', 'service_unavailable', 'Temporary failure. Retry with exponential backoff.'],
];

export default function Integration() {
  useDocumentTitle('Integration · Docs');
  return (
    <article className="max-w-[900px] [&_h2]:mt-8 [&_li]:mb-1">
      <h1>Integration</h1>
      <p className="text-[1.1rem] text-muted">
        Pjs Midnight Labs is a universal reporting and monitoring platform. Your applications send{' '}
        <code>report(&quot;Agent Name&quot;, &quot;Message&quot;, optional_data)</code> and the dashboard does
        the rest.
      </p>

      <h2 id="quick-start">Quick start</h2>
      <ol>
        <li>Create an account and verify your email address.</li>
        <li>
          Open <strong>API Keys</strong> and generate a key. Copy it immediately — it is shown only once.
        </li>
        <li>
          Send a report with the key in the <code>X-API-Key</code> header.
        </li>
        <li>Watch your agent appear on the dashboard (it updates live as reports arrive).</li>
      </ol>

      <h2 id="protocol">The reporting API</h2>
      <pre className="code-block">{`POST /v1/report
X-API-Key: pml_live_<key-id>_<secret>
Content-Type: application/json

{
  "agent": "LAI-15",
  "message": "Platforming QA completed",
  "status": "released",
  "data": {
    "project": "Learning Adventure Island",
    "ticket": "LAI-JMP-06",
    "steps": 107
  }
}`}</pre>
      <table className="table">
        <thead>
          <tr>
            <th>Field</th>
            <th>Required</th>
            <th>Rules</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>
              <code>agent</code>
            </td>
            <td>Yes</td>
            <td>
              Agent name, up to 128 characters. Unique within your account; new names are discovered
              automatically.
            </td>
          </tr>
          <tr>
            <td>
              <code>message</code>
            </td>
            <td>Yes, except for heartbeats</td>
            <td>Free text, up to 8,192 characters.</td>
          </tr>
          <tr>
            <td>
              <code>status</code>
            </td>
            <td>No</td>
            <td>
              Short status string such as <code>running</code> or <code>released</code>, up to 64 characters.
              Shown as the agent&apos;s latest status and used by the dashboard status filter. It is also
              mapped to one of <code>idle</code>, <code>assigned</code>, <code>working</code>,{' '}
              <code>testing</code>, <code>reviewing</code>, <code>blocked</code>, <code>completed</code>,{' '}
              <code>failed</code> (or <code>unknown</code>); the original text is kept.
            </td>
          </tr>
          <tr>
            <td>
              <code>event</code>
            </td>
            <td>No</td>
            <td>
              <code>message</code> (default) or <code>heartbeat</code>. A heartbeat proves the agent is alive
              without adding a message to its history; <code>message</code> is optional for heartbeats.
            </td>
          </tr>
          <tr>
            <td>
              <code>project_id</code>, <code>assignment</code>, <code>session_id</code>
            </td>
            <td>No</td>
            <td>
              The project the agent works on (a <code>prj_…</code> id), its task and its run/session.
            </td>
          </tr>
          <tr>
            <td>
              <code>git</code>
            </td>
            <td>No</td>
            <td>
              <code>{'{ repository, branch, commit_sha, pull_request, issue }'}</code> — matched against
              connected GitHub repositories to show the agent&apos;s pull request, checks and builds.
            </td>
          </tr>
          <tr>
            <td>
              <code>host</code>, <code>ai</code>, <code>execution</code>, <code>metadata</code>
            </td>
            <td>No</td>
            <td>
              <code>{'{ hostname, os }'}</code>, <code>{'{ provider, model }'}</code>,{' '}
              <code>{'{ started_at, completed_at }'}</code> and flat key/value metadata.
            </td>
          </tr>
          <tr>
            <td>
              <code>data</code>
            </td>
            <td>No</td>
            <td>
              Any JSON object of key/value pairs (strings, numbers, booleans, null, arrays, nested objects) up
              to 10 levels deep. The well-known key <code>project</code> powers the project filter; a{' '}
              <code>data.status</code> is still honoured when no top-level <code>status</code> is sent.
            </td>
          </tr>
        </tbody>
      </table>
      <p>
        The whole request may be up to 32 KiB. Everything else — account, timestamps, message IDs, ordering —
        is managed by the server. Any other top-level field is rejected; put custom values inside{' '}
        <code>data</code>.
      </p>
      <p>
        Successful response (<code>202 Accepted</code>):
      </p>
      <pre className="code-block">{`{ "success": true, "message_id": "01JF3Q9X8Z7Y6W5V4T3S2R1Q0P", "status": "accepted" }`}</pre>
      <p>
        Optional header <code>Idempotency-Key</code> (1–128 characters): retries with the same key within 24
        hours return the original <code>message_id</code> instead of creating a duplicate.
      </p>

      <h2 id="errors">Errors</h2>
      <table className="table">
        <thead>
          <tr>
            <th>HTTP</th>
            <th>Code</th>
            <th>Meaning</th>
          </tr>
        </thead>
        <tbody>
          {ERRORS.map(([status, code, meaning]) => (
            <tr key={status + code}>
              <td>{status}</td>
              <td>
                <code>{code}</code>
              </td>
              <td>{meaning}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2 id="examples">Examples</h2>
      <IntegrationExamples reportUrl={config.reportApiUrl} />

      <h2 id="status">Reported status vs. reporting freshness</h2>
      <p>
        The dashboard never guesses whether an agent is running. <strong>Status</strong> is exactly what your
        agent sent in <code>status</code> (or <code>data.status</code>). <strong>Freshness</strong>{' '}
        (&quot;Reported recently&quot; / &quot;No recent report&quot;) only reflects when the last report
        arrived, using the window set in Settings.
      </p>
      <p>
        <strong>Connectivity</strong> (online, delayed, offline) is observed separately from reports and
        heartbeats using the heartbeat thresholds in Settings (projects can override them). An agent that
        reported <code>working</code> but has gone silent is shown as offline, with its reported status still
        visible. Send a heartbeat more often than the delayed threshold (5 minutes by default).
      </p>

      <h2 id="security">Security</h2>
      <ul>
        <li>
          API keys are write-only ingestion credentials. They cannot read dashboard data or manage your
          account.
        </li>
        <li>Keys are stored only as hashes. Revocation takes effect immediately for new requests.</li>
        <li>Never put an API key in browser code or commit it to a repository. Use environment variables.</li>
        <li>Treat messages and data as potentially sensitive; avoid sending secrets or personal data.</li>
      </ul>
    </article>
  );
}
