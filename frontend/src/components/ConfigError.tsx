export function ConfigError({ problems }: { problems: string[] }) {
  return (
    <main className="mx-auto my-16 max-w-[640px] p-8" role="alert">
      <h1>Pjs Midnight Labs is not configured</h1>
      <p>The site was built without required settings:</p>
      <ul>
        {problems.map((p) => (
          <li key={p}>{p}</li>
        ))}
      </ul>
      <p>
        The Amplify backend build did not produce amplify_outputs.json. Check the Backend phase of the Amplify
        build log. See docs/deployment/amplify.md.
      </p>
    </main>
  );
}
