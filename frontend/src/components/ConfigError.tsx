export function ConfigError({ problems }: { problems: string[] }) {
  return (
    <main className="config-error" role="alert">
      <h1>Pjs Midnight Labs is not configured</h1>
      <p>The site was built without required settings:</p>
      <ul>
        {problems.map((p) => (
          <li key={p}>{p}</li>
        ))}
      </ul>
      <p>Set the VITE_* environment variables in AWS Amplify and redeploy. See docs/deployment/amplify.md.</p>
    </main>
  );
}
