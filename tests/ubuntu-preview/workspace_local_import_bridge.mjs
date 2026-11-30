import { execFile } from 'node:child_process';
import { stat } from 'node:fs/promises';
import { join } from 'node:path';
import { promisify } from 'node:util';

const execFileAsync = promisify(execFile);

export const LOCAL_IMPORT_BRIDGE_ENV = 'SCOPEHUB_WORKSPACE_LOCAL_IMPORT_BRIDGE';
export const LOCAL_IMPORT_BRIDGE_CARGO_ARGS = Object.freeze([
  'build', '--locked', '-p', 'scopehub-desktop', '--example', 'local_import_bridge',
  '--features', 'portable-test-bridge', '--target-dir', 'target',
]);

export function localImportBridgePath(root, platform = process.platform) {
  return join(root, 'target', 'debug', 'examples', platform === 'win32' ? 'local_import_bridge.exe' : 'local_import_bridge');
}

async function assertRegularFile(filePath, statFile, label) {
  if (typeof filePath !== 'string' || !filePath.trim()) {
    throw new Error(`${label} must be a non-empty file path.`);
  }
  let info;
  try {
    info = await statFile(filePath);
  } catch (error) {
    throw new Error(`${label} is unavailable at ${filePath}: ${error.message}`);
  }
  if (!info.isFile()) {
    throw new Error(`${label} is not a regular file: ${filePath}`);
  }
  return filePath;
}

export async function prebuildLocalImportBridge(
  root,
  {
    runBuild = (args, options) => execFileAsync('cargo', args, options),
    statFile = stat,
    platform = process.platform,
    env = process.env,
    timeout = 295_000,
  } = {},
) {
  const result = await runBuild([...LOCAL_IMPORT_BRIDGE_CARGO_ARGS], { cwd: root, timeout });
  const binary = localImportBridgePath(root, platform);
  await assertRegularFile(binary, statFile, 'Prebuilt local_import_bridge binary');
  env[LOCAL_IMPORT_BRIDGE_ENV] = binary;
  return {
    binary,
    buildLog: `${result?.stdout ?? ''}${result?.stderr ?? ''}`,
  };
}

export async function resolveLocalImportBridge(
  root,
  {
    env = process.env,
    statFile = stat,
    runBuild = (args, options) => execFileAsync('cargo', args, options),
    platform = process.platform,
    timeout = 295_000,
  } = {},
) {
  if (Object.prototype.hasOwnProperty.call(env, LOCAL_IMPORT_BRIDGE_ENV)) {
    const prebuilt = env[LOCAL_IMPORT_BRIDGE_ENV];
    await assertRegularFile(prebuilt, statFile, `${LOCAL_IMPORT_BRIDGE_ENV} prebuilt local_import_bridge binary`);
    return {
      binary: prebuilt,
      buildLog: `prebuilt by workspace globalSetup: ${prebuilt}\n`,
      built: false,
    };
  }
  const result = await runBuild([...LOCAL_IMPORT_BRIDGE_CARGO_ARGS], { cwd: root, timeout });
  const binary = localImportBridgePath(root, platform);
  await assertRegularFile(binary, statFile, 'Built local_import_bridge binary');
  return {
    binary,
    buildLog: `${result?.stdout ?? ''}${result?.stderr ?? ''}`,
    built: true,
  };
}
