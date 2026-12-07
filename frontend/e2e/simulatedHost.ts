import { execFileSync, spawn, type ChildProcess } from 'node:child_process';
import { chownSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { API } from './helpers';

/**
 * Runs scripts/simulate_host.py as a child process: the real Orchestrator host package with the SIMULATED
 * provider only (no AI CLI, no credentials), in a throwaway git repository inside a temporary directory.
 * It only ever talks to the loopback local API (the script refuses any other URL as well).
 *
 * The Orchestrator never executes jobs as root and has no override, so the host process is never root: when
 * this test process runs as root (some development sandboxes and containers), the host is started as the
 * dedicated unprivileged user from `scripts/setup_sim_user.sh` (default `pmlsim`, or `PML_SIM_USER`) through
 * `setpriv`. As an ordinary user (CI runners, developer machines) it is started directly.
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
    const python = process.env.PYTHON ?? 'python3';
    const env = { ...process.env, PYTHONUNBUFFERED: '1' };
    let command = python;
    let commandArgs = args;
    if (process.getuid?.() === 0) {
      const user = unprivilegedUser();
      // Only this temporary directory (token file and host workdir) is handed to the unprivileged user.
      chownSync(this.dir, user.uid, user.gid);
      chownSync(tokenFile, user.uid, user.gid);
      command = 'setpriv';
      commandArgs = [
        `--reuid=${user.uid}`,
        `--regid=${user.gid}`,
        '--init-groups',
        '--',
        resolveExecutable(python),
        ...args,
      ];
      Object.assign(env, { HOME: user.home, USER: user.name, LOGNAME: user.name });
    }
    const child = spawn(command, commandArgs, { stdio: ['ignore', 'pipe', 'pipe'], env });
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

interface UnprivilegedUser {
  name: string;
  uid: number;
  gid: number;
  home: string;
}

/** The dedicated simulation user (created by scripts/setup_sim_user.sh). Never root. */
function unprivilegedUser(): UnprivilegedUser {
  const name = process.env.PML_SIM_USER ?? 'pmlsim';
  if (!/^[a-z_][a-z0-9_-]{0,31}$/.test(name)) throw new Error('PML_SIM_USER is not a valid user name');
  let entry: string;
  try {
    entry = execFileSync('getent', ['passwd', name], { encoding: 'utf8' }).trim();
  } catch {
    throw new Error(
      `running as root: the simulated host must run as an unprivileged user, but "${name}" does not exist. ` +
        'Create it once with scripts/setup_sim_user.sh (the Orchestrator never executes jobs as root).',
    );
  }
  const [, , uid, gid, , home] = entry.split(':');
  const user = { name, uid: Number(uid), gid: Number(gid), home: home || '/nonexistent' };
  if (!Number.isInteger(user.uid) || user.uid === 0 || !Number.isInteger(user.gid) || user.gid === 0)
    throw new Error(`"${name}" is not an unprivileged user`);
  return user;
}

function resolveExecutable(name: string): string {
  if (name.includes('/')) return name;
  return execFileSync('sh', ['-c', 'command -v "$0"', name], { encoding: 'utf8' }).trim() || name;
}
