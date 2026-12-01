"""Run canonical Python discovery in bounded isolated worker processes."""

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
import tempfile
import unittest
import warnings


DEFAULT_JOBS = 4
SHARD_SIZE = 20
START_DIR, PATTERN, TOP_LEVEL_DIR = 'tests', 'test_*.py', '.'
SERIAL_OPTIONS = {'verbosity': 2, 'durations': 0, 'warnings': 'default' if not sys.warnoptions else None}
OUTCOME_FIELDS = ('errors', 'failures', 'expectedFailures', 'skipped', 'unexpectedSuccesses')
RESULT_FIELDS = ('collectedDurations', *OUTCOME_FIELDS)
PRIORITY_MODULES = {
    'tests.project.test_delivery': 0,
    'tests.project.test_integration': 1,
    'tests.project.test_worktree_retirement': 2,
    'tests.project.test_review_acceptance': 3,
    'tests.project.test_verification_scope': 4,
    'tests.project.test_development': 5,
    'tests.project.test_verification_scheduling': 6,
    'tests.project.test_ci': 7,
    'tests.project.test_diagnostic_references': 8,
    'tests.project.test_ci_artifacts': 9,
}


def test_cases(test):
    if type(test) is unittest.TestSuite:
        for child in test:
            yield from test_cases(child)
    else:
        yield test


def can_shard_module(name, cases, shard_size):
    """Shard only large modules without module/class setup or teardown hooks."""
    if shard_size <= 0 or len(cases) <= shard_size:
        return False
    if len({case.id() for case in cases}) != len(cases):
        return False
    module = sys.modules.get(name)
    if module is None or hasattr(module, 'setUpModule') or hasattr(module, 'tearDownModule'):
        return False
    base_setup = getattr(unittest.TestCase.setUpClass, '__func__', unittest.TestCase.setUpClass)
    base_teardown = getattr(unittest.TestCase.tearDownClass, '__func__', unittest.TestCase.tearDownClass)
    for cls in {type(case) for case in cases}:
        if (getattr(cls.setUpClass, '__func__', cls.setUpClass) is not base_setup
                or getattr(cls.tearDownClass, '__func__', cls.tearDownClass) is not base_teardown):
            return False
    return True


def build_inventory(loader, suite, *, shard_size=SHARD_SIZE):
    """Keep custom discovery and synthetic import outcomes on the serial route."""
    if loader.errors or any(getattr(module, 'load_tests', None) for name, module in list(sys.modules.items())
                            if name == START_DIR or name.startswith(START_DIR + '.')):
        return [], {}
    modules = {}
    units = []
    for name, raw_cases in groupby(test_cases(suite), key=lambda case: type(case).__module__):
        cases = list(raw_cases)
        # Import-time SkipTest produces a synthetic case owned by unittest.loader.
        if (name == unittest.TestLoader.__module__ or name in modules
                or not all(isinstance(case, unittest.TestCase) for case in cases)):
            return [], {}
        ids = [case.id() for case in cases]
        modules[name] = ids
        if can_shard_module(name, cases, shard_size):
            for part, offset in enumerate(range(0, len(ids), shard_size)):
                units.append({
                    'id': f'{name}.part{part:02d}',
                    'module': name,
                    'cases': ids[offset:offset + shard_size],
                    'whole_module': False,
                })
        else:
            units.append({
                'id': name,
                'module': name,
                'cases': ids,
                'whole_module': True,
            })
    return units, modules


class SuiteResult(unittest.TextTestResult):
    def getDescription(self, test):
        return test if isinstance(test, str) else super().getDescription(test)


class UnitResult(SuiteResult):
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


def run_unit(unit_id, directory):
    data = read_inventory(directory)
    unit = data['units'][unit_id]
    module_name = unit['module']
    expected_module = data['modules'][module_name]
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromName(module_name)
    discovered = list(test_cases(suite))
    if loader.errors or [test.id() for test in discovered] != expected_module:
        raise RuntimeError(f'{unit_id}: worker discovery differs from the canonical inventory: {loader.errors}')

    if unit['whole_module']:
        target = suite
    else:
        wanted = set(unit['cases'])
        selected = [case for case in discovered if case.id() in wanted]
        if [case.id() for case in selected] != unit['cases']:
            raise RuntimeError(f'{unit_id}: worker shard selection differs from the canonical inventory')
        target = unittest.TestSuite(selected)

    with (directory / f'{unit_id}.progress').open('w', encoding='utf-8', buffering=1) as progress:
        result = UnitResult(TestStream(sys.stderr), progress)
        with warnings.catch_warnings():
            if SERIAL_OPTIONS['warnings']:
                warnings.simplefilter(SERIAL_OPTIONS['warnings'])
            result.startTestRun()
            try:
                target(result)
            finally:
                result.stopTestRun()
    write_json(directory / f'{unit_id}.json', result.summary())
    return 0 if result.wasSuccessful() else 1


def run_unit_process(unit_id, directory):
    with (directory / f'{unit_id}.log').open('wb') as output:
        # Inherit the outer check's Job Object/process tree. No new session or breakaway.
        command = [sys.executable, '-u', '-m', 'scripts.python_suite', '--unit', unit_id]
        return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                              env={**os.environ, 'SCOPEHUB_PYTHON_SUITE_DIR': str(directory),
                                   'PYTHONIOENCODING': 'utf-8:backslashreplace'}).returncode


def copy_unit_log(directory, unit_id, output):
    path = directory / f'{unit_id}.log'
    if path.is_file():
        with path.open('rb') as source:
            shutil.copyfileobj(source, output)
        output.flush()


def schedule_key(unit):
    module = unit['module']
    rank = PRIORITY_MODULES.get(module, 20 if module.startswith('tests.project.') else 30)
    return (rank, -len(unit['cases']), unit['id'])


def run_parallel(directory, units, modules, jobs):
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        'order': [unit['id'] for unit in units],
        'modules': modules,
        'units': {unit['id']: unit for unit in units},
    }
    write_json(directory / 'inventory.json', payload)
    print(f'Python discovery: {sum(map(len, modules.values()))} cases in {len(modules)} modules '
          f'({len(units)} units); {jobs} workers (reported CPUs: {os.cpu_count()}).', file=sys.stderr, flush=True)

    def collect(result):
        scheduled = sorted(units, key=schedule_key)
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            pending = {unit['id']: pool.submit(run_unit_process, unit['id'], directory) for unit in scheduled}
            failures = []
            for unit in units:
                unit_id = unit['id']
                try:
                    code = pending[unit_id].result()
                    summary = json.loads((directory / f'{unit_id}.json').read_text(encoding='utf-8'))
                    failed = bool(summary['errors'] or summary['failures'] or summary['unexpectedSuccesses'])
                    if code != int(failed):
                        raise RuntimeError(f'exit {code} disagrees with its unittest result')
                except (OSError, ValueError, RuntimeError) as error:
                    failures.append(f'{unit_id}: {error}')
                    continue
                merge_result(result, summary)
        if failures:
            raise RuntimeError('\n'.join(failures))
        for unit in units:
            copy_unit_log(directory, unit['id'], sys.stderr.buffer)

    result = unittest.TextTestRunner(resultclass=SuiteResult, **SERIAL_OPTIONS).run(collect)
    (directory / 'published').touch()
    return result


def append_incomplete_suite(directory, output):
    """Recover progress from files after the harness has stopped all writers."""
    try:
        data = read_inventory(directory)
    except FileNotFoundError:
        return
    except (ValueError, OSError) as error:
        output.write(f'\nPython suite inventory unavailable: {error}\n'.encode('utf-8', errors='replace'))
        return
    output.write(b'\nPython suite stopped before publishing its result. Unit output follows.\n')
    unfinished = []
    details = StringIO()
    completed = SuiteResult(TestStream(details), descriptions=True, verbosity=2, durations=0)
    for unit_id in data['order']:
        cases = data['units'][unit_id]['cases']
        started = (directory / f'{unit_id}.log').is_file()
        if started:
            copy_unit_log(directory, unit_id, output)
            output.write(b'\n')
        summary = directory / f'{unit_id}.json'
        if summary.is_file():
            merge_result(completed, json.loads(summary.read_text(encoding='utf-8')))
            continue
        state = 'before, between or after cases' if started else 'not started'
        finished = Counter()
        progress = directory / f'{unit_id}.progress'
        if progress.is_file():
            with progress.open(encoding='utf-8') as stream:
                for line in stream:
                    if not line.endswith('\n'):
                        break  # A killed worker can leave an incomplete final write.
                    action, case, chunk = json.loads(line)
                    merge_result(completed, chunk)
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
        unfinished.append((started, f'{unit_id}: {state}. {len(remaining)} unfinished; first: '
                                    f'{remaining[0] if remaining else "(unit finalization)"}.'))

    completed.printErrors()
    if completed.collectedDurations:
        details.write('Recorded Python case durations\n')
        for test, elapsed in sorted(completed.collectedDurations, key=lambda row: -row[1]):
            details.write(f'{elapsed:.3f}s     {test}\n')
    # Leave active cases at the end, within the harness's failure log tail.
    lines = '\n'.join(line for _, line in sorted(unfinished))
    details.write('\nUnfinished Python units:\n'
                  + (lines or 'All units wrote results before suite finalization stopped.') + '\n')
    output.write(details.getvalue().encode('utf-8', errors='backslashreplace'))


def discover_group(loader, group):
    if group == 'all':
        return loader.discover(START_DIR, PATTERN, TOP_LEVEL_DIR)
    if group == 'project':
        return loader.discover('tests/project', PATTERN, TOP_LEVEL_DIR)
    # The root is a package. Preserve any custom root discovery rather than omitting its cases.
    if getattr(__import__(START_DIR), 'load_tests', None):
        return loader.discover(START_DIR, PATTERN, TOP_LEVEL_DIR)
    suites = []
    for path in sorted(Path(START_DIR).iterdir()):
        if path.name == 'project':
            continue
        if path.is_dir() and (path / '__init__.py').is_file():
            suites.append(loader.discover(str(path), PATTERN, TOP_LEVEL_DIR))
        elif path.is_file() and path.match(PATTERN):
            suites.append(loader.loadTestsFromName(f'{START_DIR}.{path.stem}'))
    return unittest.TestSuite(suites)


def main():
    default = min(DEFAULT_JOBS, os.cpu_count() or 1)
    parser = argparse.ArgumentParser()
    parser.add_argument('--jobs', type=int, choices=range(1, DEFAULT_JOBS + 1), default=default)
    parser.add_argument('--shard-size', type=int, default=SHARD_SIZE)
    parser.add_argument('--group', choices=('all', 'product', 'project'), default='all')
    parser.add_argument('--unit', help=argparse.SUPPRESS)
    args = parser.parse_args()
    journal = os.environ.get('SCOPEHUB_PYTHON_SUITE_DIR')
    if args.unit:
        return run_unit(args.unit, Path(journal))
    loader = unittest.TestLoader()
    suite = discover_group(loader, args.group)
    units, modules = build_inventory(loader, suite, shard_size=args.shard_size) if args.jobs > 1 else ([], {})
    if units:
        try:
            if journal:
                result = run_parallel(Path(journal), units, modules, min(args.jobs, len(units)))
            else:
                with tempfile.TemporaryDirectory(prefix='scopehub-python-suite-') as scratch:
                    result = run_parallel(Path(scratch), units, modules, min(args.jobs, len(units)))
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
