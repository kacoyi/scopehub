"""Exercise the ordinary Python check with isolated discovery and interruption."""

from contextlib import redirect_stdout
from io import StringIO
import hashlib
import json
import os
from pathlib import Path
import select
import sys
from tempfile import TemporaryDirectory
from textwrap import dedent
import unittest
from unittest.mock import patch

from scripts import check
from scripts.project import checkout_git_environment


REPO = Path(__file__).resolve().parents[2]


class PythonSuiteTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.root / 'tests').mkdir()
        (self.root / 'tests/__init__.py').touch()
        catalog = json.loads((REPO / 'project/checks.json').read_text(encoding='utf-8'))
        self.command = check.check_command(next(item for item in catalog['checks']
                                                if item['id'] == 'python-contracts-workers'))
        self.env = {**checkout_git_environment(), 'PYTHONPATH': str(REPO), 'PYTHONUNBUFFERED': '1'}

    def module(self, name, source):
        (self.root / f'tests/test_{name}.py').write_text(dedent(source), encoding='utf-8')

    def execute(self, label, jobs, *, cancel=None, timeout=30):
        token = check.CHECK_CONSOLE.set(check.CheckConsole())
        try:
            with patch.object(check, 'ROOT', self.root), redirect_stdout(StringIO()):
                record = check.execute('python-contracts-workers', [*self.command, '--jobs', str(jobs)],
                                       self.env, self.root / label, timeout, cancel=cancel)
        finally:
            check.CHECK_CONSOLE.reset(token)
        data = (self.root / record['log']).read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), record['log_sha256'])
        return record, data.decode('utf-8').replace('\r\n', '\n')

    def test_parallel_discovery_preserves_fixtures_and_terminal_results(self):
        self.module('a', """
            import os
            import unittest
            from pathlib import Path

            def setUpModule():
                Path('module').write_text('setup')

            def tearDownModule():
                Path('module').write_text(Path('module').read_text() + ' teardown')

            class Cases(unittest.TestCase):
                @classmethod
                def setUpClass(cls):
                    assert Path('module').read_text() == 'setup'
                    cls.setup = True

                @classmethod
                def tearDownClass(cls):
                    assert cls.setup
                    Path('class-cleaned').touch()

                def test_pass(self):
                    self.assertTrue(self.setup)
                    self.assertEqual('setup', Path('module').read_text())

                def test_assertion(self):
                    with self.subTest(control='assertion'):
                        self.assertEqual('0', os.environ.get('M0_200_TEST_FAILURE', '0'), 'calculation differs')

                @unittest.expectedFailure
                def test_expected_failure(self):
                    self.fail('known failure')

                @unittest.expectedFailure
                def test_unexpected_success(self):
                    if os.environ.get('M0_200_TEST_FAILURE', '0') == '0':
                        self.fail('known failure')

                @unittest.skip('fixture platform skip')
                def test_skip(self):
                    self.fail('skipped case ran')

            class SkippedClass(unittest.TestCase):
                @classmethod
                def setUpClass(cls):
                    raise unittest.SkipTest('class setup did not apply')

                def test_never_runs(self):
                    self.fail('setup skipped this case')
        """)
        self.module('b', """
            import unittest

            class Cases(unittest.TestCase):
                def test_other(self):
                    self.assertEqual(12, 4 * 3)
        """)
        for fail in ('0', '1'):
            self.env['M0_200_TEST_FAILURE'] = fail
            with self.subTest(fail=fail):
                serial, serial_log = self.execute(f'serial-{fail}', 1)
                parallel, parallel_log = self.execute(f'parallel-{fail}', 2)
                self.assertEqual(int(fail), serial['exit_code'])
                self.assertEqual(serial['exit_code'], parallel['exit_code'])
                self.assertEqual(serial['status'], parallel['status'])
                self.assertIn('7 cases in 2 modules; 2 workers', parallel_log)
                expected = ('FAILED (failures=1, skipped=2, expected failures=1, unexpected successes=1)'
                            if fail == '1' else 'OK (skipped=2, expected failures=2)')
                for log in (serial_log, parallel_log):
                    self.assertIn('Ran 6 tests', log)
                    self.assertEqual(expected, log.strip().splitlines()[-1])
                    self.assertIn('Slowest test durations', log)
                    self.assertIn("skipped 'fixture platform skip'", log)
                    self.assertIn("skipped 'class setup did not apply'", log)
                    self.assertEqual(fail == '1', 'AssertionError:' in log)
                    if fail == '1':
                        self.assertIn('calculation differs', log)
                        self.assertIn('UNEXPECTED SUCCESS: test_unexpected_success', log)
                def case_lines(log):
                    return [line for line in log.splitlines() if ' ... ' in line]
                self.assertEqual(case_lines(serial_log), case_lines(parallel_log))
                self.assertEqual('setup teardown', (self.root / 'module').read_text())
                self.assertTrue((self.root / 'class-cleaned').exists())

        self.module('aborted', """
            import os
            import unittest

            class Cases(unittest.TestCase):
                def test_aborted(self):
                    os._exit(0)
        """)
        aborted, log = self.execute('aborted', 2)
        self.assertEqual(('failed', 2), (aborted['status'], aborted['exit_code']))
        self.assertIn('running tests.test_aborted.Cases.test_aborted', log)
        self.assertNotRegex(log, r'(?m)^OK')

    def test_interruption_retains_the_current_case_and_reaps_the_worker_tree(self):
        self.module('a', """
            import subprocess
            import sys
            import time
            import unittest

            class Cases(unittest.TestCase):
                def test_child(self):
                    script = ("from pathlib import Path; import os, time; "
                              "Path('child-pid').write_text(str(os.getpid())); "
                              "Path('child-ready').touch(); time.sleep(60)")
                    subprocess.Popen([sys.executable, '-c', script],
                                     start_new_session=sys.platform == 'linux')
                    time.sleep(60)

                def test_queued_in_module(self):
                    self.fail('interrupted module continued')
        """)
        self.module('b', """
            import unittest
            class Cases(unittest.TestCase):
                def test_quick(self):
                    pass
        """)
        handle = None

        def cancel():
            nonlocal handle
            if handle is not None:
                return True
            result = self.root / 'interrupted/python-suite/tests.test_b.json'
            if not (self.root / 'child-ready').is_file() or not result.is_file():
                return False
            pid = int((self.root / 'child-pid').read_text())
            if sys.platform == 'win32':
                import _winapi
                handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
                self.addCleanup(_winapi.CloseHandle, handle)
            elif sys.platform == 'linux':
                handle = os.pidfd_open(pid)
                self.addCleanup(os.close, handle)
            return True

        record, log = self.execute('interrupted', 2, cancel=cancel)
        self.assertEqual(('failed', 'interrupted', None),
                         (record['status'], record['reason_code'], record['exit_code']), log)
        self.assertIn('running tests.test_a.Cases.test_child. 2 unfinished', log)
        self.assertIn('test_quick (tests.test_b.Cases.test_quick) ... ok', log)
        self.assertNotIn('Ran 2 tests', log)
        if sys.platform == 'win32':
            import _winapi
            self.assertEqual(_winapi.WAIT_OBJECT_0, _winapi.WaitForSingleObject(handle, 0))
        elif sys.platform == 'linux':
            self.assertEqual([handle], select.select([handle], [], [], 0)[0])

    def test_incomplete_module_retains_completed_assertion_and_duration(self):
        self.module('a', """
            import os
            import time
            import unittest

            class Cases(unittest.TestCase):
                def test_assertion(self):
                    self.assertEqual(7, 8, 'completed assertion')

                def test_next(self):
                    mode = os.environ['M0_200_TEST_STOP']
                    if mode == 'exit':
                        os._exit(7)
                    if mode == 'subtest-keyboard':
                        with self.subTest(check='before interrupt'):
                            self.fail('subtest before interrupt')
                    if mode in ('keyboard', 'subtest-keyboard'):
                        raise KeyboardInterrupt
                    time.sleep(60)
        """)
        self.module('b', """
            import unittest

            class Cases(unittest.TestCase):
                def test_quick(self):
                    pass
        """)
        for mode in ('exit', 'keyboard', 'subtest-keyboard', 'timeout'):
            with self.subTest(mode=mode):
                self.env['M0_200_TEST_STOP'] = mode
                record, log = self.execute(mode, 2, timeout=5)
                self.assertEqual('failed', record['status'], log)
                if mode == 'timeout':
                    self.assertEqual('timeout', record['reason_code'])
                else:
                    self.assertEqual(2, record['exit_code'])
                self.assertIn('1 unfinished; first: tests.test_a.Cases.test_next.', log)
                self.assertIn('Traceback (most recent call last):', log)
                self.assertIn('AssertionError: 7 != 8 : completed assertion', log)
                self.assertRegex(log, r'\d+\.\d+s +test_assertion \(tests\.test_a\.Cases\.test_assertion\)')
                if mode == 'subtest-keyboard':
                    self.assertIn('AssertionError: subtest before interrupt', log)
                self.assertIn('test_quick (tests.test_b.Cases.test_quick) ... ok', log)
                self.assertNotRegex(log, r'(?m)^OK')

    def test_import_time_platform_skip_preserves_serial_discovery_result(self):
        self.module('a', """
            import unittest

            class Cases(unittest.TestCase):
                def test_first(self):
                    pass
        """)
        self.module('b', """
            import unittest

            raise unittest.SkipTest('platform feature unavailable')
        """)
        self.module('c', """
            import unittest

            class Cases(unittest.TestCase):
                def test_last(self):
                    pass
        """)
        for jobs in (1, 2):
            record, log = self.execute(f'skip-{jobs}', jobs)
            self.assertEqual(('passed', 0), (record['status'], record['exit_code']), log)
            self.assertEqual([
                'test_first (tests.test_a.Cases.test_first) ... ok',
                "tests.test_b (unittest.loader.ModuleSkipped.tests.test_b) ... skipped 'platform feature unavailable'",
                'test_last (tests.test_c.Cases.test_last) ... ok',
            ], [line for line in log.splitlines() if ' ... ' in line])
            self.assertIn('Ran 3 tests', log)
            self.assertTrue(log.endswith('OK (skipped=1)\n'))

        self.module('b', "raise ImportError('broken module')")
        record, log = self.execute('import-error', 2)
        self.assertEqual(('failed', 1), (record['status'], record['exit_code']), log)
        self.assertIn('ERROR: tests.test_b (unittest.loader._FailedTest.tests.test_b)', log)
        self.assertIn('ImportError: broken module', log)
