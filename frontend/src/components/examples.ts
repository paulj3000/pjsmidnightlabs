export function examples(reportUrl: string): { id: string; label: string; code: string }[] {
  const url = reportUrl || 'https://your-api-endpoint/v1/report';
  return [
    {
      id: 'python-sdk',
      label: 'Python SDK',
      code: `# pip install ./sdk/python   (from the pjsmidnightlabs repository)
# export PML_API_URL="${url}"
# export PML_API_KEY="pml_live_..."
from pjsmidnightlabs import Reporter

reporter = Reporter()  # reads PML_API_URL / PML_API_KEY

reporter.report("LAI-15", "Agent started", status="running")
reporter.report(
    "LAI-15",
    "Development completed",
    {"project": "Learning Adventure Island", "ticket": "LAI-JMP-06", "steps": 107},
    status="released",
)`,
    },
    {
      id: 'python',
      label: 'Python (requests)',
      code: `import os
import requests

resp = requests.post(
    os.environ["PML_API_URL"],
    headers={"X-API-Key": os.environ["PML_API_KEY"]},
    json={
        "agent": "LAI-15",
        "message": "Agent started",
        "status": "running",
        "data": {"project": "Learning Adventure Island"},
    },
    timeout=10,
)
resp.raise_for_status()
print(resp.json()["message_id"])`,
    },
    {
      id: 'curl',
      label: 'Bash / curl',
      code: `export PML_API_URL="${url}"
export PML_API_KEY="pml_live_..."

curl -X POST "$PML_API_URL" \\
  -H "Content-Type: application/json" \\
  -H "X-API-Key: $PML_API_KEY" \\
  -d '{
    "agent": "LAI-15",
    "message": "Agent started",
    "status": "running",
    "data": {
      "project": "Learning Adventure Island"
    }
  }'`,
    },
    {
      id: 'node',
      label: 'Node.js',
      code: `// Node.js 18+ (built-in fetch)
const res = await fetch(process.env.PML_API_URL, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json', 'X-API-Key': process.env.PML_API_KEY },
  body: JSON.stringify({
    agent: 'Stocks-03',
    message: 'Paper trading analysis completed',
    status: 'completed',
    data: { symbols_analyzed: 150, candidates: 12 },
  }),
  signal: AbortSignal.timeout(10_000),
});
if (!res.ok) console.error('PML report failed', res.status, await res.text());`,
    },
    {
      id: 'javascript',
      label: 'JavaScript',
      code: `// Server-side JavaScript (Deno, Bun, Cloudflare Workers, etc.).
// Never embed an API key in code that runs in a user's browser.
async function report(agent, message, status, data) {
  try {
    const res = await fetch(PML_API_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-API-Key': PML_API_KEY },
      body: JSON.stringify({ agent, message, status, data }), // undefined fields are omitted
    });
    return res.ok ? (await res.json()).message_id : null;
  } catch {
    return null; // reporting must never break the agent
  }
}

await report('LAI-15', 'Agent started', 'running', { project: 'Learning Adventure Island' });`,
    },
    {
      id: 'powershell',
      label: 'PowerShell',
      code: `$env:PML_API_URL = "${url}"
$env:PML_API_KEY = "pml_live_..."

$body = @{
  agent   = "Grayskull-WSL"
  message = "Nightly build finished"
  status  = "success"
  data    = @{ duration_seconds = 412 }
} | ConvertTo-Json -Depth 10

Invoke-RestMethod -Method Post -Uri $env:PML_API_URL \`
  -Headers @{ "X-API-Key" = $env:PML_API_KEY } \`
  -ContentType "application/json" -Body $body`,
    },
  ];
}
