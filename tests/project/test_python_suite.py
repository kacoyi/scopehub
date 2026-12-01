"""Verify parallel sharded Python suite parity, hook preservation and failure recovery."""

import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

from scripts import check as harness
from scripts import python_suite


ROOT = Path(__file__).resolve().parents[2]


def write_module(directory, name, source):
    tests = directory / 'tests'
    tests.mkdir(parents=True, exist_ok=True)
    (tests / '__init__.py').write_text('', encoding='utf-8')
    path = tests / f'{name}.py'
    path.write_text(textwrap.dedent(source).lstrip(), encoding='utf-8')
    return path


def run_suite(cwd, *extra_args, suite_dir=None, timeout=30):
    env = {
        **os.environ,
        'PYTHONPATH': str(ROOT) + (os.pathsep + os.environ['PYTHONPATH'] if os.environ.get('PYTHONPATH') else ''),
    }
    if suite_dir is not None:
        env['SCOPEHUB_PYTHON_SUITE_DIR'] = str(suite_dir)
    else:
        env.pop('SCOPEHUB_PYTHON_SUITE_DIR', None)
    return subprocess.run(
        [sys.executable, '-m', 'scripts.python_suite', *extra_args],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout,
    )


class PythonSuiteTests(unittest.TestCase):
    def test_product_and_project_inventory_partition_full_discovery(self):
        def identities(group):
            loader = unittest.TestLoader()
            suite = python_suite.discover_group(loader, group)
            self.assertEqual([], loader.errors)
            return [case.id() for case in python_suite.test_cases(suite)]

        product, governance = identities('product'), identities('project')
        self.assertTrue(product and governance)
        self.assertFalse(set(product).intersection(governance))
        self.assertTrue(all(name.startswith('tests.project.') for name in governance))
        self.assertCountEqual(product + governance, identities('all'))

    def test_parallel_sharding_matches_serial_and_preserves_hooks(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            marker = workspace / 'hooks.log'
            write_module(workspace, 'test_large', """
                import unittest

                class LargeTests(unittest.TestCase):
                    def test_a_pass(self):
                        with self.subTest(case=1):
                            self.assertEqual(2 + 2, 4)

                    def test_b_skip(self):
                        self.skipTest('explicit skip')

                    @unittest.expectedFailure
                    def test_c_xfail(self):
                        self.fail('expected')

                    def test_d_pass(self):
                        self.assertTrue(True)

                    def test_e_pass(self):
                        self.assertIn('x', 'xyz')

                @unittest.skip('class skipped')
                class SkippedClassTests(unittest.TestCase):
                    def test_f_skipped(self):
                        self.fail('should not run')
            """)
            write_module(workspace, 'test_hooks', f"""
                from pathlib import Path
                import unittest

                MARKER = Path({str(marker)!r})

                def setUpModule():
                    with MARKER.open('a', encoding='utf-8') as out:
                        out.write('module_setup\\n')

                def tearDownModule():
                    with MARKER.open('a', encoding='utf-8') as out:
                        out.write('module_teardown\\n')

                class HookedTests(unittest.TestCase):
                    @classmethod
                    def setUpClass(cls):
                        with MARKER.open('a', encoding='utf-8') as out:
                            out.write('class_setup\\n')

                    @classmethod
                    def tearDownClass(cls):
                        with MARKER.open('a', encoding='utf-8') as out:
                            out.write('class_teardown\\n')

                    def test_one(self):
                        self.assertTrue(True)

                    def test_two(self):
                        self.assertTrue(True)

                    def test_three(self):
                        self.assertTrue(True)
            """)

            serial = run_suite(workspace, '--jobs', '1')
            self.assertEqual(serial.returncode, 0, serial.stderr)
            self.assertIn('Ran 9 tests', serial.stderr)
            self.assertIn('OK (skipped=2, expected failures=1)', serial.stderr)
            marker.unlink()

            suite_dir = workspace / 'suite-journal'
            parallel = run_suite(workspace, '--jobs', '2', '--shard-size', '2', suite_dir=suite_dir)
            self.assertEqual(parallel.returncode, 0, parallel.stderr)
            self.assertIn('Ran 9 tests', parallel.stderr)
            self.assertIn('OK (skipped=2, expected failures=1)', parallel.stderr)
            self.assertTrue((suite_dir / 'published').is_file())
            self.assertEqual(
                marker.read_text(encoding='utf-8').splitlines(),
                ['module_setup', 'class_setup', 'class_teardown', 'module_teardown'],
            )
            inventory = json.loads((suite_dir / 'inventory.json').read_text(encoding='utf-8'))
            self.assertEqual(
                [unit_id for unit_id in inventory['order'] if unit_id.startswith('tests.test_large')],
                ['tests.test_large.part00', 'tests.test_large.part01', 'tests.test_large.part02'],
            )
            self.assertIn('tests.test_hooks', inventory['units'])
            self.assertTrue(inventory['units']['tests.test_hooks']['whole_module'])

    def test_worker_abnormal_zero_exit_fails_and_preserves_prior_outcomes(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            write_module(workspace, 'test_crash', """
                import os
                import unittest

                class CrashTests(unittest.TestCase):
                    def test_01_pass(self):
                        self.assertEqual(1, 1)

                    def test_02_fail(self):
                        self.assertEqual(1, 2, 'visible pre-crash assertion')

                    def test_03_crash(self):
                        os._exit(0)

                    def test_04_after(self):
                        self.assertTrue(True)
            """)
            suite_dir = workspace / 'suite-journal'
            completed = run_suite(workspace, '--jobs', '2', '--shard-size', '10', suite_dir=suite_dir)
            self.assertEqual(completed.returncode, 2, completed.stderr)
            self.assertFalse((suite_dir / 'published').exists())

            recovered = tempfile.SpooledTemporaryFile(max_size=65536)
            self.addCleanup(recovered.close)
            python_suite.append_incomplete_suite(suite_dir, recovered)
            recovered.seek(0)
            text = recovered.read().decode('utf-8')
            self.assertIn('visible pre-crash assertion', text)
            self.assertIn('Recorded Python case durations', text)
            self.assertIn('test_01_pass', text)
            self.assertIn('running tests.test_crash.CrashTests.test_03_crash', text)
            self.assertIn('2 unfinished; first: tests.test_crash.CrashTests.test_03_crash', text)

    def test_import_time_skip_and_load_tests_fall_back_to_serial(self):
        for name, source, expected in [
            (
                'test_import_skip',
                """
                import unittest
                raise unittest.SkipTest('optional backend missing')
                """,
                'OK (skipped=1)',
            ),
            (
                'test_custom_loader',
                """
                import unittest

                class CustomCase(unittest.TestCase):
                    def test_custom(self):
                        self.assertTrue(True)

                def load_tests(loader, tests, pattern):
                    return loader.loadTestsFromTestCase(CustomCase)
                """,
                'Ran 1 test',
            ),
        ]:
            with self.subTest(module=name), tempfile.TemporaryDirectory() as temporary:
                workspace = Path(temporary)
                write_module(workspace, name, source)
                suite_dir = workspace / 'suite-journal'
                completed = run_suite(workspace, '--jobs', '2', suite_dir=suite_dir)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertIn(expected, completed.stderr)
                self.assertFalse(suite_dir.exists())

    def test_check_harness_appends_incomplete_suite_and_cleans_up_timeout(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            pid_file = workspace / 'grandchild.pid'
            write_module(workspace, 'test_timeout', f"""
                from pathlib import Path
                import subprocess
                import sys
                import time
                import unittest

                class SlowTests(unittest.TestCase):
                    def test_01_fast(self):
                        self.assertTrue(True)

                    def test_02_hang(self):
                        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
                        Path({str(pid_file)!r}).write_text(str(child.pid), encoding='utf-8')
                        time.sleep(60)
            """)
            run_dir = workspace / '.reports' / 'runs' / 'timeout-fixture'
            run_dir.mkdir(parents=True)
            env = {
                **os.environ,
                'PYTHONPATH': str(ROOT) + (os.pathsep + os.environ['PYTHONPATH'] if os.environ.get('PYTHONPATH') else ''),
            }
            original_root = harness.ROOT
            try:
                harness.ROOT = workspace
                record = harness.execute(
                    'python-contracts-workers',
                    [sys.executable, '-m', 'scripts.python_suite', '--jobs', '2'],
                    env,
                    run_dir,
                    timeout=3,
                )
            finally:
                harness.ROOT = original_root
            self.assertEqual(record['status'], 'failed')
            self.assertEqual(record.get('reason_code'), 'timeout')
            self.assertFalse((run_dir / 'python-suite').exists())
            log_text = (run_dir / 'python-contracts-workers.log').read_text(encoding='utf-8')
            self.assertIn('Python suite stopped before publishing its result.', log_text)
            self.assertIn('test_02_hang', log_text)
            if pid_file.is_file():
                pid = int(pid_file.read_text(encoding='utf-8').strip())
                if sys.platform != 'win32':
                    with self.assertRaises(ProcessLookupError):
                        os.kill(pid, 0)

    def test_straggler_project_modules_are_shardable_and_hooked_modules_stay_whole(self):
        loader = unittest.TestLoader()
        for module_name, expected in [
            ('tests.project.test_delivery', True),
            ('tests.project.test_worktree_retirement', True),
            ('tests.project.test_dependencies', False),
        ]:
            importlib.import_module(module_name)
            cases = list(python_suite.test_cases(loader.loadTestsFromName(module_name)))
            self.assertEqual(
                python_suite.can_shard_module(module_name, cases, python_suite.SHARD_SIZE),
                expected,
                module_name,
            )


if __name__ == '__main__':
    unittest.main()
