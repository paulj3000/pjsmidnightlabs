import { gitHubAppValues } from '../utils/githubAppValues';
import { CopyButton } from './CopyButton';

/** Copyable GitHub App registration values for the site being viewed. */
export function GitHubAppValues({ apiUrl, origin }: { apiUrl: string; origin: string }) {
  const rows = gitHubAppValues(apiUrl, origin);
  return (
    <section aria-labelledby="github-app-values" className="my-6 rounded-card border border-line bg-elev p-4">
      <h2 id="github-app-values" className="mt-0!">
        Values for this deployment
      </h2>
      <p className="text-muted">
        These are computed for the site you are viewing ({origin}). Copy them into the GitHub App form in step
        1.
      </p>
      <dl className="m-0 flex flex-col gap-3">
        {rows.map((r) => (
          <div key={r.field} data-testid="github-app-value" className="flex flex-col gap-1">
            <dt className="font-semibold">{r.field}</dt>
            <dd className="m-0 flex flex-wrap items-center gap-2">
              {r.value ? (
                <>
                  <code className="wrap-anywhere">{r.value}</code>
                  <CopyButton text={r.value} label={`Copy ${r.field}`} />
                </>
              ) : (
                <span className="text-muted">
                  {r.field === 'Webhook URL'
                    ? 'Not available: this site has no API URL configured.'
                    : '(empty)'}
                </span>
              )}
            </dd>
            <dd className="m-0 text-[0.85rem] text-muted">{r.note}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
