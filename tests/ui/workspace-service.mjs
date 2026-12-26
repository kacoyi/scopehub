import { execFile, spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { readlinkSync } from 'node:fs';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { promisify } from 'node:util';

const ui = fileURLToPath(new URL('../../apps/desktop/ui/', import.meta.url));
const vite = pathToFileURL(join(ui, 'node_modules/vite/dist/node/index.js')).href;
const writerGate = new URL('./workspace-writer-gate.mjs', import.meta.url).href;
const workspaceBridge = fileURLToPath(new URL(`../../target/debug/workspace_bridge${process.platform === 'win32' ? '.exe' : ''}`, import.meta.url));
const exec = promisify(execFile);

export async function withTemporaryWorkspaceProfile(use) {
  const temp = await mkdtemp(join(tmpdir(), 'scopehub-layout-test-'));
  const directory = join(temp, 'profile');
  try {
    await exec(workspaceBridge, ['--prepare-profile-root', directory], { timeout: 12_000 });
    await use({ directory, id: `synthetic-layout-${randomUUID()}`, workspaceId: 'main' });
  } finally {
    await rm(temp, { recursive: true, force: true });
  }
}

const service = `
  const [entry, mode, port, gate, writerPath] = process.argv.slice(1);
  const writers = new Set();
  if (writerPath) {
    const { subscribe } = await import('node:diagnostics_channel');
    subscribe('child_process', ({ process: child }) => {
      child.once('spawn', () => {
        if (child.spawnfile !== writerPath) return;
        writers.add(child);
        child.once('exit', () => writers.delete(child));
      });
    });
  }
  const shutdown = Promise.withResolvers();
  let closing = !process.connected;
  function requestClose() {
    closing = true;
    shutdown.resolve();
  }
  process.once('disconnect', requestClose);
  process.on('message', message => {
    if (message === 'close') requestClose();
    if (message === 'observe-writer') {
      process.send({ owner: process.ppid, service: process.pid,
        writers: Array.from(writers, child => ({ pid: child.pid, args: child.spawnargs })) });
    }
  });

  let server;
  async function start() {
    if (closing) return;
    if (gate) (await import(gate)).installPublishedRevisionGate();
    const { createServer } = await import(entry);
    if (closing) return;
    server = await createServer({ mode,
      server: { host: '127.0.0.1', port: Number(port), strictPort: true, watch: null, hmr: false, ws: false },
    });
    if (closing) return;
    await server.listen();
    if (!closing && process.connected) {
      process.send(server.httpServer.address().port, error => { if (error) requestClose(); });
    }
  }

  try {
    await start();
    if (!closing) await shutdown.promise;
  } finally {
    try {
      await server?.close();
    } finally {
      if (process.connected) process.disconnect();
    }
  }
`;

// In a nested PID namespace the system procfs reports host PIDs and cannot
// identify the test's children. Observe the direct child at spawn in that case.
const nestedPids = process.platform === 'linux' && Number(readlinkSync('/proc/self')) !== process.pid;
export async function observeWriter(child, profile, probe) {
  if (!nestedPids) return probe();
  const observed = once(child, 'message', { signal: AbortSignal.timeout(5000) });
  child.send('observe-writer');
  const [{ owner, service, writers }] = await observed;
  const expected = [workspaceBridge, profile.directory, profile.id, profile.workspaceId ?? 'main'];
  if (owner !== process.pid || service !== child.pid || writers.length !== 1
      || JSON.stringify(writers[0].args) !== JSON.stringify(expected)) {
    throw new Error('Expected exactly one owned workspace writer for the test profile');
  }
  process.kill(writers[0].pid, 0);
  return writers[0].pid;
}

export function spawnWorkspaceService(profile, { port = 0, gateStatus = false, entry = vite } = {}) {
  return spawn(process.execPath, ['--input-type=module', '--eval', service, entry, 'ubuntu-workspace',
    String(port), gateStatus ? writerGate : '', nestedPids ? workspaceBridge : ''], {
    cwd: ui,
    env: {
      ...process.env,
      SCOPEHUB_WORKSPACE_PROFILE_ROOT: profile.directory,
      SCOPEHUB_WORKSPACE_PROFILE_ID: profile.id,
      SCOPEHUB_WORKSPACE_ID: profile.workspaceId ?? 'main',
    },
    stdio: ['ignore', 'pipe', 'pipe', 'ipc'],
  });
}

export async function closeWorkspaceService(child, closed) {
  if (child.connected) child.send('close', () => {});
  const grace = setTimeout(() => child.kill('SIGKILL'), 7_000);
  try { return await closed; }
  finally { clearTimeout(grace); }
}
