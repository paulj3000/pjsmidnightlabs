import { spawn, type ChildProcess } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { API } from './helpers';

/**
 * Runs scripts/simulate_host.py as a child process: the real Orchestrator host package with the SIMULATED
 * provider only (no AI CLI, no credentials), in a throwaway git repository inside a temporary directory.
 * It only ever talks to the loopback local API (the script refuses any other URL as well).
 */
export class SimulatedHost {
  private child: ChildProcess | null = null;
  private dir: string | null = null;
  private output = '';

  /** Starts the host with an enrollment token. The token goes through a 0600 file, never the command line. */
  start(token: string, options: { repository: string; displayName: string; slowSeconds: number }) {
    if (this.child) throw new Error('the simulated host is already running');
    if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(API))
      throw new Error('the simulated host only runs against 127.0.0.1');
    this.dir = mkdtempSync(join(tmpdir(), 'pml-e2e-host-'));
    const tokenFile = join(this.dir, 'enrollment-token');
    writeFileSync(tokenFile, `${token}\n`, { mode: 0o600 });
    const script = fileURLToPath(new URL('../../scripts/simulate_host.py', import.meta.url));
    const args = [
      script,
      '--token-file',
      tokenFile,
      '--api-url',
      API,
      '--repository',
      options.repository,
      '--display-name',
      options.displayName,
      '--slow-seconds',
      String(options.slowSeconds),
      // A new directory inside ours, so it is removed with ours even if the process has to be killed.
      '--workdir',
      join(this.dir, 'host'),
    ];
    // The Orchestrator refuses to run jobs as root. Throwaway containers that only run as root (some CI and
    // development sandboxes) lift that guard for this simulated process only.
    if (process.getuid?.() === 0) args.push('--allow-root-simulated');
    const child = spawn(process.env.PYTHON ?? 'python3', args, {
      stdio: ['ignore', 'pipe', 'pipe'],
      env: { ...process.env, PYTHONUNBUFFERED: '1' },
    });
    const keep = (chunk: Buffer) => {
      this.output = (this.output + chunk.toString()).slice(-20_000);
    };
    child.stdout?.on('data', keep);
    child.stderr?.on('data', keep);
    this.child = child;
  }

  /** The host process's recent output (for failure messages; it never contains the token). */
  log() {
    const exit = this.child?.exitCode;
    return `${exit != null ? `[simulated host exited with ${exit}]\n` : ''}${this.output}`;
  }

  /** Stops the host (SIGTERM, then SIGKILL) and removes the temporary directory. */
  async stop() {
    const child = this.child;
    this.child = null;
    if (child && child.exitCode === null && child.signalCode === null) {
      const exited = new Promise<void>((resolve) => child.once('exit', () => resolve()));
      child.kill('SIGTERM');
      const timer = setTimeout(() => child.kill('SIGKILL'), 20_000);
      await exited;
      clearTimeout(timer);
    }
    if (this.dir) rmSync(this.dir, { recursive: true, force: true });
    this.dir = null;
  }
}
