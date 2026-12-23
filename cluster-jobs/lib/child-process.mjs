import { spawn } from 'node:child_process';
import os from 'node:os';
import path from 'node:path';

// WSL's Windows host can survive the launcher. Never let it inherit an install
// directory that the updater must rename. System32 is stable across releases;
// non-Windows development/test processes use the host's temporary directory.
export const launcherChildCwd = process.platform === 'win32'
  ? path.join(process.env.SystemRoot || 'C:\\Windows', 'System32') : os.tmpdir();

export function spawnLauncherProcess(file, args, options = {}, spawnProcess = spawn) {
  if (Object.hasOwn(options, 'cwd')) throw new TypeError('Launcher child cwd is fixed; use an explicit process boundary for another directory.');
  return spawnProcess(file, args, { ...options, cwd: launcherChildCwd });
}
