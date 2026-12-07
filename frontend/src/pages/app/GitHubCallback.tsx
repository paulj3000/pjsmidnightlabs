import { useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { Loading, Notice } from '../../components/States';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';

/**
 * Return point after installing or authorizing the GitHub App. The authorization code is exchanged by
 * the backend (which verifies the signed state and that the user can access the installation); the
 * browser never sees a GitHub token.
 */
export default function GitHubCallback() {
  useDocumentTitle('Connecting GitHub');
  const api = useApi();
  const [params] = useSearchParams();
  const [result, setResult] = useState<{ kind: 'success' | 'error' | 'warning'; text: string } | null>(null);
  const started = useRef(false);
  const code = params.get('code') ?? '';
  const state = params.get('state') ?? '';
  const installationId = params.get('installation_id');
  const setupAction = params.get('setup_action') ?? undefined;

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    if (!code || !state) return;
    api
      .connectGitHub({
        code,
        state,
        ...(installationId && /^\d+$/.test(installationId)
          ? { installation_id: Number(installationId) }
          : {}),
        ...(setupAction ? { setup_action: setupAction } : {}),
      })
      .then((r) =>
        setResult(
          r.connected.length
            ? {
                kind: 'success',
                text: `Connected ${r.connected.length} GitHub installation(s). Choose repositories to track.`,
              }
            : {
                kind: 'warning',
                text: r.skipped.length
                  ? 'That GitHub installation is already connected to another account.'
                  : 'No installation of the GitHub App was found for your GitHub user.',
              },
        ),
      )
      .catch((err) => setResult({ kind: 'error', text: errorMessage(err) }));
  }, [api, code, state, installationId, setupAction]);

  // GitHub can return without a code (e.g. setup_action=request when an organization owner must approve).
  const missing: typeof result =
    !code || !state
      ? setupAction === 'request'
        ? {
            kind: 'warning',
            text: 'The installation was requested and needs approval by an organization owner on GitHub.',
          }
        : {
            kind: 'error',
            text: 'GitHub did not return an authorization. Start the connection again from the GitHub page.',
          }
      : null;
  const shown = missing ?? result;

  return (
    <div className="mx-auto max-w-[720px]">
      <h1>Connecting GitHub</h1>
      {!shown ? (
        <Loading label="Verifying the GitHub installation…" />
      ) : (
        <Notice kind={shown.kind}>{shown.text}</Notice>
      )}
      {shown && (
        <Link className="btn btn-primary" to="/github">
          Go to GitHub settings
        </Link>
      )}
    </div>
  );
}
