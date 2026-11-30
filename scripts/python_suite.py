"""Run canonical Python discovery, with bounded module processes on Windows."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from itertools import groupby
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
import warnings


DEFAULT_WINDOWS_JOBS = 4
START_DIR, PATTERN, TOP_LEVEL_DIR = 'tests', 'test_*.py', '.'
SERIAL_OPTIONS = {'verbosity': 2, 'durations': 0, 'warnings': 'default' if not sys.warnoptions else None}
OUTCOME_FIELDS = ('errors', 'failures', 'expectedFailures', 'skipped', 'unexpectedSuccesses')
RESULT_FIELDS = ('collectedDurations', *OUTCOME_FIELDS)


def test_cases(test):
    if type(test) is unittest.TestSuite:
        for child in test:
            yield from test_cases(child)
    else:
        yield test


def module_inventory(loader, suite):
    """Keep custom discovery and synthetic import outcomes on the serial route."""
    if loader.errors or any(getattr(module, 'load_tests', None) for name, module in list(sys.modules.items())
                            if name == START_DIR or name.startswith(START_DIR + '.')):
        return {}
    inventory = {}
    for name, cases in groupby(test_cases(suite), key=lambda case: type(case).__module__):
        cases = list(cases)
        # Import-time SkipTest produces a synthetic case owned by unittest.loader.
        if (name == unittest.TestLoader.__module__ or name in inventory
                or not all(isinstance(case, unittest.TestCase) for case in cases)):
            return {}
        inventory[name] = [case.id() for case in cases]
    return inventory


class SuiteResult(unittest.TextTestResult):
    def getDescription(self, test):
        return test if isinstance(test, str) else super().getDescription(test)


class ModuleResult(SuiteResult):
    def __init__(self, stream, progress):
        super().__init__(stream, descriptions=True, verbosity=2, durations=0)
        self.progress = progress
        self.saved = {}
        self.succeeded = False

    def checkpoint(self, action, case=None):
        data = self.summary(self.saved)
        if action == 'stop':
            # unittest calls stopTest even when a test unwinds without a result.
            # A subtest outcome can precede an interruption of its parent case.
            if sys.exception() is None and (self.succeeded or any(data[field] for field in OUTCOME_FIELDS)):
                action = 'finish'
        self.progress.write(json.dumps([action, case, data]) + '\n')
        self.saved = {field: len(getattr(self, field)) for field in RESULT_FIELDS}
        self.saved['testsRun'] = self.testsRun

    def startTest(self, test):
        self.succeeded = False
        self.checkpoint('start', test.id())
        super().startTest(test)

    def addSuccess(self, test):
        super().addSuccess(test)
        self.succeeded = True

    def stopTest(self, test):
        super().stopTest(test)
        self.checkpoint('stop', test.id())

    def stopTestRun(self):
        self.checkpoint('finalize')
        super().stopTestRun()

    def summary(self, saved=None):
        saved = saved or {}
        data = {'testsRun': self.testsRun - saved.get('testsRun', 0),
                'collectedDurations': self.collectedDurations[saved.get('collectedDurations', 0):]}
        for name in ('errors', 'failures', 'expectedFailures', 'skipped'):
            data[name] = [(self.getDescription(test), detail) for test, detail in getattr(self, name)[saved.get(name, 0):]]
        data['unexpectedSuccesses'] = [self.getDescription(test)
                                       for test in self.unexpectedSuccesses[saved.get('unexpectedSuccesses', 0):]]
        return data


class TestStream:
    def __init__(self, stream):
        self.write = stream.write
        self.flush = stream.flush

    def writeln(self, message=''):
        self.write(message + '\n')


def read_inventory(directory):
    return json.loads((directory / 'inventory.json').read_text(encoding='utf-8'))


def write_json(path, data):
    staged = path.with_suffix('.tmp')
    staged.write_text(json.dumps(data), encoding='utf-8')
    staged.replace(path)


def merge_result(result, summary):
    result.testsRun += summary['testsRun']
    for field in RESULT_FIELDS:
        getattr(result, field).extend(summary[field])


def run_module(name, directory):
    expected = read_inventory(directory)[name]
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromName(name)
    if loader.errors or [test.id() for test in test_cases(suite)] != expected:
        raise RuntimeError(f'{name}: worker discovery differs from the canonical inventory: {loader.errors}')

    with (directory / f'{name}.progress').open('w', encoding='utf-8', buffering=1) as progress:
        result = ModuleResult(TestStream(sys.stderr), progress)
        with warnings.catch_warnings():
            if SERIAL_OPTIONS['warnings']:
                warnings.simplefilter(SERIAL_OPTIONS['warnings'])
            result.startTestRun()
            try:
                suite(result)
            finally:
                result.stopTestRun()
    write_json(directory / f'{name}.json', result.summary())
    return 0 if result.wasSuccessful() else 1


def run_module_process(name, directory):
    with (directory / f'{name}.log').open('wb') as output:
        # Inherit the outer check's Job Object/process tree. No new session or breakaway.
        command = [sys.executable, '-u', '-m', 'scripts.python_suite', '--module', name]
        return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                              env={**os.environ, 'PYTHONIOENCODING': 'utf-8:backslashreplace'}).returncode


def copy_module_log(directory, name, output):
    path = directory / f'{name}.log'
    if path.is_file():
        with path.open('rb') as source:
            shutil.copyfileobj(source, output)
        output.flush()


def run_parallel(directory, inventory, jobs):
    directory.mkdir()
    write_json(directory / 'inventory.json', inventory)
    print(f'Python discovery: {sum(map(len, inventory.values()))} cases in {len(inventory)} modules; '
          f'{jobs} workers (reported CPUs: {os.cpu_count()}).', file=sys.stderr, flush=True)

    def collect(result):
        # Start the largest groups first, then replay outputs in discovery order.
        # A fresh interpreter per module isolates environment and module-global state.
        names = sorted(inventory, key=lambda name: -len(inventory[name]))
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            pending = {name: pool.submit(run_module_process, name, directory) for name in names}
            failures = []
            for name in inventory:
                try:
                    code = pending[name].result()
                    summary = json.loads((directory / f'{name}.json').read_text(encoding='utf-8'))
                    failed = bool(summary['errors'] or summary['failures'] or summary['unexpectedSuccesses'])
                    if code != int(failed):
                        raise RuntimeError(f'exit {code} disagrees with its unittest result')
                except (OSError, ValueError, RuntimeError) as error:
                    failures.append(f'{name}: {error}')
                    continue
                merge_result(result, summary)
        if failures:
            raise RuntimeError('\n'.join(failures))
        for name in inventory:
            copy_module_log(directory, name, sys.stderr.buffer)

    result = unittest.TextTestRunner(resultclass=SuiteResult, **SERIAL_OPTIONS).run(collect)
    (directory / 'published').touch()
    return result


def append_incomplete_suite(directory, output):
    """Recover progress from files after the harness has stopped all writers."""
    try:
        inventory = read_inventory(directory)
    except FileNotFoundError:
        return
    except (ValueError, OSError) as error:
        output.write(f'\nPython suite inventory unavailable: {error}\n'.encode('utf-8', errors='replace'))
        return
    output.write(b'\nPython suite stopped before publishing its result. Module output follows.\n')
    unfinished = []
    details = StringIO()
    completed = SuiteResult(TestStream(details), descriptions=True, verbosity=2, durations=0)
    for name, cases in inventory.items():
        started = (directory / f'{name}.log').is_file()
        if started:
            copy_module_log(directory, name, output)
            output.write(b'\n')
        summary = directory / f'{name}.json'
        if summary.is_file():
            merge_result(completed, json.loads(summary.read_text(encoding='utf-8')))
            continue
        state = 'before, between or after cases' if started else 'not started'
        finished = Counter()
        progress = directory / f'{name}.progress'
        if progress.is_file():
            with progress.open(encoding='utf-8') as stream:
                for line in stream:
                    if not line.endswith('\n'):
                        break  # A killed worker can leave an incomplete final write.
                    action, case, data = json.loads(line)
                    merge_result(completed, data)
                    if action == 'start':
                        state = f'running {case}'
                    elif action == 'stop':
                        state = f'interrupted {case}'
                    elif action == 'finish':
                        finished[case] += 1
                        state = 'before, between or after cases'
        remaining = []
        for case in cases:
            if finished[case]:
                finished[case] -= 1
            else:
                remaining.append(case)
        unfinished.append((started, f'{name}: {state}. {len(remaining)} unfinished; first: '
                                    f'{remaining[0] if remaining else "(module finalization)"}.'))

    completed.printErrors()
    if completed.collectedDurations:
        details.write('Recorded Python case durations\n')
        for test, elapsed in sorted(completed.collectedDurations, key=lambda row: -row[1]):
            details.write(f'{elapsed:.3f}s     {test}\n')
    # Leave active cases at the end, within the harness's failure log tail.
    lines = '\n'.join(line for _, line in sorted(unfinished))
    details.write('\nUnfinished Python modules:\n'
                  + (lines or 'All modules wrote results before suite finalization stopped.') + '\n')
    output.write(details.getvalue().encode('utf-8', errors='backslashreplace'))


def main():
    default = min(DEFAULT_WINDOWS_JOBS, os.cpu_count() or 1) if sys.platform == 'win32' else 1
    parser = argparse.ArgumentParser()
    parser.add_argument('--jobs', type=int, choices=range(1, DEFAULT_WINDOWS_JOBS + 1), default=default)
    parser.add_argument('--module', help=argparse.SUPPRESS)
    args = parser.parse_args()
    journal = os.environ.get('SCOPEHUB_PYTHON_SUITE_DIR')
    if args.module:
        return run_module(args.module, Path(journal))
    loader = unittest.TestLoader()
    suite = loader.discover(START_DIR, PATTERN, TOP_LEVEL_DIR)
    inventory = module_inventory(loader, suite) if args.jobs > 1 and journal else {}
    if inventory:
        try:
            result = run_parallel(Path(journal), inventory, min(args.jobs, len(inventory)))
        except (RuntimeError, OSError) as error:
            print(f'Python suite could not finish: {error}', file=sys.stderr, flush=True)
            return 2
    else:
        result = unittest.TextTestRunner(**SERIAL_OPTIONS).run(suite)
    if not result.wasSuccessful():
        return 1
    return 0 if result.testsRun or result.skipped else 5


if __name__ == '__main__':
    raise SystemExit(main())
