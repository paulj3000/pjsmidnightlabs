import { Link } from 'react-router';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';

export default function Home() {
  useDocumentTitle('');
  return (
    <div className="home">
      <section className="hero">
        <p className="eyebrow">Pjs Midnight Labs</p>
        <h1>Agent Monitoring &amp; Development Operations</h1>
        <p className="lead">
          One tiny API call — <code>report(&quot;Agent Name&quot;, &quot;Message&quot;, data)</code> — and
          every agent, orchestrator, CI pipeline or script you run shows up on a private, live dashboard.
        </p>
        <div className="hero-actions">
          <Link to="/signup" className="btn btn-primary">
            Create a free account
          </Link>
          <Link to="/docs" className="btn btn-secondary">
            Read the docs
          </Link>
        </div>
      </section>
      <section className="feature-grid" aria-label="Features">
        <div className="card">
          <h2>Report in one line</h2>
          <p className="muted">
            Send an agent name, a message and any JSON you like. No schemas, projects or setup.
          </p>
        </div>
        <div className="card">
          <h2>Agents appear automatically</h2>
          <p className="muted">
            New agents are discovered the moment they first report, with full message history.
          </p>
        </div>
        <div className="card">
          <h2>Private by design</h2>
          <p className="muted">
            Every account is isolated. Ingestion keys are hashed, revocable and write-only.
          </p>
        </div>
        <div className="card">
          <h2>Serverless and reliable</h2>
          <p className="muted">
            Reports are queued durably, processed idempotently and survive retries and reordering.
          </p>
        </div>
      </section>
      <section className="card code-sample" aria-label="Example">
        <h2>Example</h2>
        <pre>{`curl -X POST "$PML_API_URL" \\
  -H "Content-Type: application/json" \\
  -H "X-API-Key: $PML_API_KEY" \\
  -d '{"agent": "LAI-15", "message": "Agent started", "data": {"status": "running"}}'`}</pre>
      </section>
    </div>
  );
}
