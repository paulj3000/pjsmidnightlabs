import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router';
import { Field } from '../../../components/Form';
import { trelloAuthorizeUrl } from '../../../components/integrations/integrationLabels';
import { IntegrationsPage, SecretField } from '../../../components/integrations/IntegrationsKit';
import { Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';

export default function ConnectTrello() {
  useDocumentTitle('Connect Trello');
  return (
    <IntegrationsPage
      title="Connect Trello"
      description="Credentials are sent once over HTTPS, verified with Trello, and stored encrypted on the server. They are never shown again."
      breadcrumb={<Link to="/integrations">← Integrations</Link>}
    >
      <ConnectForm />
    </IntegrationsPage>
  );
}

function ConnectForm() {
  const api = useApi();
  const navigate = useNavigate();
  const [name, setName] = useState('Trello');
  // Credentials live in state only while the user types; they are cleared the moment the form is
  // submitted, whatever the outcome.
  const [apiKey, setApiKey] = useState('');
  const [token, setToken] = useState('');
  const [appSecret, setAppSecret] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const authorizeUrl = trelloAuthorizeUrl(apiKey);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!name.trim() || !apiKey.trim() || !token.trim()) return;
    const input = {
      name: name.trim(),
      api_key: apiKey.trim(),
      token: token.trim(),
      ...(appSecret.trim() ? { app_secret: appSecret.trim() } : {}),
    };
    setApiKey('');
    setToken('');
    setAppSecret('');
    setBusy(true);
    setError(null);
    try {
      const connection = await api.integrations.connectTrello(input);
      navigate(`/integrations/${connection.connection_id}`);
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <section className="card" aria-labelledby="connect-heading">
        <h2 id="connect-heading">Trello credentials</h2>
        <form onSubmit={submit} autoComplete="off" className="max-w-[640px]">
          <Field
            label="Connection name"
            value={name}
            maxLength={100}
            required
            onChange={(e) => setName(e.target.value)}
          />
          <SecretField
            label="Trello API key"
            value={apiKey}
            required
            maxLength={128}
            onChange={(e) => setApiKey(e.target.value)}
            hint="From your Trello Power-Up admin page (trello.com/power-ups/admin)."
          />
          <SecretField
            label="Trello token"
            value={token}
            required
            maxLength={512}
            onChange={(e) => setToken(e.target.value)}
            hint={
              authorizeUrl ? (
                <>
                  Generate a read-only token with your key:{' '}
                  <a href={authorizeUrl} target="_blank" rel="noopener noreferrer">
                    authorize Midnight Labs on Trello (read access, 30 days)
                    <span className="sr-only"> (opens in a new tab)</span>
                  </a>
                  .
                </>
              ) : (
                'Enter your API key first to get a link that generates a read-only token on Trello.'
              )
            }
          />
          <SecretField
            label="Application secret (optional)"
            value={appSecret}
            maxLength={256}
            onChange={(e) => setAppSecret(e.target.value)}
            hint="Only needed to verify Trello change notifications (webhooks). Without it, changes are picked up by scheduled and manual synchronization."
          />
          {error && (
            <Notice kind="error">
              {error} For your security the credentials were cleared; enter them again to retry.
            </Notice>
          )}
          <button
            type="submit"
            className="btn btn-primary"
            disabled={busy || !name.trim() || !apiKey.trim() || !token.trim()}
          >
            {busy ? 'Verifying with Trello…' : 'Connect Trello'}
          </button>
        </form>
      </section>
      <section className="card" aria-labelledby="connect-help-heading">
        <h2 id="connect-help-heading">What Midnight Labs can do</h2>
        <ul className="pl-5 text-[0.9rem]">
          <li>
            <strong>Read by default.</strong> A token created with <code>scope=read</code> lets Midnight Labs
            discover your boards and import lists, cards, labels, comments and members.
          </li>
          <li>
            <strong>Writing needs two steps.</strong> To let Midnight Labs create, update, move or comment on
            cards, you need a token created with <code>scope=read,write</code> <em>and</em> you must
            explicitly enable writes, per permission, on the connection page afterwards. Writes are off until
            you do.
          </li>
          <li>
            <strong>Nothing is ever deleted.</strong> Midnight Labs never deletes, archives or closes Trello
            cards, and never moves a card into a completion list without user verification.
          </li>
          <li>
            <strong>Credentials stay on the server.</strong> They are not stored in your browser and are never
            displayed again. You can rotate or disconnect at any time.
          </li>
        </ul>
      </section>
    </div>
  );
}
