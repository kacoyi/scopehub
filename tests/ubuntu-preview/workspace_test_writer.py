"""Observe or interrupt the SQLite writer belonging to this browser test's Vite process."""

import os
import signal
import sys
from pathlib import Path

import psutil


# In a nested Linux PID namespace, psutil indexes the mounted procfs while
# Node and signal delivery use the IDs local to the test process.
PROBE_PID = int(os.readlink('/proc/self')) if sys.platform == 'linux' else os.getpid()


def local_pid(process):
    if PROBE_PID == os.getpid():
        return process.pid
    # Only follow the probe's parent and its descendants, never search
    # unrelated namespaces for a matching local PID.
    def ids(pid):
        status = Path(f'/proc/{pid}/status').read_text()
        return next(line for line in status.splitlines() if line.startswith('NSpid:')).split()[1:]

    namespace_ids = ids(process.pid)
    if len(namespace_ids) != len(ids('self')):
        raise RuntimeError('Expected the browser test PID namespace')
    return int(namespace_ids[-1])


def owning_node(probe, expected_pid, redirector):
    owner = probe.parent()
    if owner is not None and redirector is not None:
        actual = Path(owner.exe())
        if actual.name.lower() == redirector.name.lower() and actual.parent.resolve() == redirector.parent.resolve():
            owner = owner.parent()
    if owner is None or local_pid(owner) != expected_pid or Path(owner.exe()).stem.lower() != 'node':
        raise RuntimeError('The browser test must own the process probe')
    return owner


def owned_writer(owner, server_pid, executable):
    executable = executable.resolve()
    hosts = [child for child in owner.children() if local_pid(child) == server_pid
             and Path(child.exe()).stem.lower() == 'node' and 'ubuntu-workspace' in child.cmdline()]
    if len(hosts) != 1:
        raise RuntimeError('The test no longer owns its workspace service')
    host = hosts[0]
    writers = [child for child in host.children() if Path(child.exe()).resolve() == executable]
    if len(writers) != 1:
        raise RuntimeError('Expected one local workspace writer')
    writer = writers[0]
    if host.parent() != owner or writer.parent() != host:
        raise RuntimeError('The test no longer owns its workspace writer')
    return writer


def main():
    owner_pid, server_pid, *action_args = sys.argv[1:]
    root = Path(__file__).resolve().parents[2]
    windows = os.name == 'nt'
    redirector = root / '.venv' / 'Scripts' / 'python.exe' if windows else None
    owner = owning_node(psutil.Process(PROBE_PID), int(owner_pid), redirector)
    executable = root / 'target/debug' / ('workspace_bridge.exe' if windows else 'workspace_bridge')
    writer = owned_writer(owner, int(server_pid), executable)
    pid = local_pid(writer)
    if action_args:
        action, observed_pid = action_args
        if pid != int(observed_pid):
            raise RuntimeError('The observed workspace writer has changed')
        if PROBE_PID == os.getpid():
            {'suspend': writer.suspend, 'resume': writer.resume, 'kill': writer.kill}[action]()
        else:
            descriptor = os.pidfd_open(pid)
            try:
                if not writer.is_running() or local_pid(writer) != pid:
                    raise RuntimeError('The observed workspace writer has changed')
                signal.pidfd_send_signal(descriptor, {
                    'suspend': signal.SIGSTOP, 'resume': signal.SIGCONT, 'kill': signal.SIGKILL,
                }[action])
            finally:
                os.close(descriptor)
    print(pid)


if __name__ == '__main__':
    main()
