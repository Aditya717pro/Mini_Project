import { spawn, spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const frontend = join(root, 'frontend');
const backend = join(root, 'backend');
const isWindows = process.platform === 'win32';
const npmCommand = isWindows ? 'npm.cmd' : 'npm';
const venvPython = join(
  backend,
  '.venv',
  isWindows ? 'Scripts' : 'bin',
  isWindows ? 'python.exe' : 'python',
);

if (!existsSync(venvPython)) {
  console.error('Backend environment not found. Run "npm install" first.');
  process.exit(1);
}

const migration = spawnSync(venvPython, ['-m', 'alembic', 'upgrade', 'head'], {
  cwd: backend,
  stdio: 'inherit',
  env: { ...process.env },
});
if (migration.status !== 0) {
  console.error('Database migration failed. The server will still try to start; check backend/.env and DB state.');
}

const children = [];
let shuttingDown = false;

function spawnNpm(args, cwd) {
  if (process.env.npm_execpath) {
    return spawn(process.execPath, [process.env.npm_execpath, ...args], {
      cwd,
      stdio: 'inherit',
    });
  }
  return spawn(npmCommand, args, {
    cwd,
    stdio: 'inherit',
    shell: isWindows,
  });
}

function terminate(child) {
  if (child.exitCode !== null || child.signalCode !== null) return;
  if (isWindows) {
    spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], {
      stdio: 'ignore',
    });
    return;
  }
  child.kill('SIGTERM');
}

function shutdown(code) {
  if (shuttingDown) return;
  shuttingDown = true;
  for (const child of children) terminate(child);
  setTimeout(() => process.exit(code), 400);
}

function start(name, child) {
  children.push(child);
  child.on('error', (error) => {
    console.error(`[${name}] failed to start: ${error.message}`);
  });
  child.on('exit', (code, signal) => {
    if (shuttingDown) return;
    console.error(`[${name}] stopped (code ${code ?? 'null'}, signal ${signal ?? 'none'})`);
    if (name === 'backend') {
      console.error('[backend] Frontend is still running. Fix the backend error, then restart with "npm run dev".');
    }
  });
}

const frontendProcess = spawnNpm(['--prefix', 'frontend', 'run', 'dev'], root);
start('frontend', frontendProcess);

let backendRestarts = 0;
let backendStartedAt = Date.now();
let backendChild = null;

function startBackend() {
  const backendProcess = spawn(
    venvPython,
    [
      '-m',
      'uvicorn',
      'app.main:app',
      '--loop',
      'app.uvicorn_loop:selector_loop_factory',
      '--host',
      '127.0.0.1',
      '--port',
      '8000',
    ],
    { cwd: backend, stdio: 'inherit', env: { ...process.env } },
  );
  if (backendChild !== null) {
    const index = children.indexOf(backendChild);
    if (index >= 0) children.splice(index, 1);
  }
  backendChild = backendProcess;
  children.push(backendProcess);
  backendStartedAt = Date.now();
  backendProcess.on('error', (error) => {
    console.error(`[backend] failed to start: ${error.message}`);
  });
  backendProcess.on('exit', (code, signal) => {
    if (shuttingDown) return;
    console.error(`[backend] stopped (code ${code ?? 'null'}, signal ${signal ?? 'none'})`);
    const uptimeMs = Date.now() - backendStartedAt;
    if (uptimeMs > 30_000) backendRestarts = 0;
    backendRestarts += 1;
    if (backendRestarts > 5) {
      console.error('[backend] stopped repeatedly. Fix the backend error, then restart with "npm run dev".');
      return;
    }
    const delayMs = Math.min(1000 * backendRestarts, 5000);
    console.error(`[backend] restarting in ${delayMs / 1000}s...`);
    setTimeout(() => {
      if (!shuttingDown) startBackend();
    }, delayMs);
  });
}

startBackend();

console.log('MedDataHub development servers starting');
console.log('  Frontend: http://localhost:5173');
console.log('  API docs: http://127.0.0.1:8000/docs');
console.log('Press Ctrl+C to stop both.');

process.on('SIGINT', () => {
  console.log('\nStopping MedDataHub development servers...');
  shutdown(0);
});
process.on('SIGTERM', () => {
  shutdown(0);
});
