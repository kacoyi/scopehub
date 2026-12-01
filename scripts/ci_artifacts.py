"""Select publishable evidence from a fresh hosted verification run."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

if __package__:
    from .check import (PRIVATE_CHECK_LOGS, WINDOWS_LANES, ci_provenance, redacted_check_log,
                        windows_lane_checks, windows_lanes_run_id)
    from .project import (ProjectError, digest, file_digest, json_bytes, load_project,
                          project_definition_hash, source_identity, task_definition_hash, validate_model, windows_x64)
    from .timing import (TIMING_FILE, duration, generated_contracts_sample, job_summary, report_sample,
                         windows_aggregate_cache)
    from .verification_evidence import (
        EXTERNAL_CLIENT_CHECK, FIELD_ACTIONS, RUN_OBSERVATION_CHECKS, LocalFieldObservation,
        capture_run_observation, field_observation,
        hosted_artifact_path, hosted_candidate_manifest, hosted_candidate_observation, hosted_field_record,
        evidence_json, integration_validation, release_artifacts, validate_notice,
    )
    from .verification_scope import SCOPED_PROFILES, ci_base, ci_event_checkout, require_ancestor
else:
    from check import (PRIVATE_CHECK_LOGS, WINDOWS_LANES, ci_provenance, redacted_check_log,
                       windows_lane_checks, windows_lanes_run_id)
    from project import (ProjectError, digest, file_digest, json_bytes, load_project,
                         project_definition_hash, source_identity, task_definition_hash, validate_model, windows_x64)
    from timing import (TIMING_FILE, duration, generated_contracts_sample, job_summary, report_sample,
                        windows_aggregate_cache)
    from verification_evidence import (
        EXTERNAL_CLIENT_CHECK, FIELD_ACTIONS, RUN_OBSERVATION_CHECKS, LocalFieldObservation,
        capture_run_observation, field_observation,
        hosted_artifact_path, hosted_candidate_manifest, hosted_candidate_observation, hosted_field_record,
        evidence_json, integration_validation, release_artifacts, validate_notice,
    )
    from verification_scope import SCOPED_PROFILES, ci_base, ci_event_checkout, require_ancestor

ROOT = Path(__file__).resolve().parents[1]
SCOPE_FILE = 'verification-scope.json'
WINDOWS_GENERATOR_SAMPLE = 'windows-generator-sample.json'
FROZEN_CONSUMER_OUTPUT = 'desktop-workspace-a-briefl-74ef0-fore-a-confirmed-revocation'
SCOPE_FIELDS = {'profile', 'reason_code', 'base', 'checkout', 'change_count'}
COMMIT_SHA = re.compile(r'(?!0{40})[0-9a-f]{40}')
NATIVE_REVISION_ACCESS = 'windows-published-revision-access'
NATIVE_REVISION_OBSERVATION_LIMIT = 128 * 1024
NATIVE_REVISION_BINARY_LIMIT = 256 * 1024 * 1024
BROWSER_OUTPUTS = {
    'market-live-stream': ('results.json', 'market-stream-', ('synthetic-replay-final.png',)),
    'market-quality-states': ('results.json', 'market-quality-', ('synthetic-market-quality.png',)),
    'market-workflow': ('results.json', 'market-workflow-', ('synthetic-market-workflow.png',)),
    'market-worker-interruption': ('results.json', 'worker-interruption-', ()),
    'market-recovery-ui': ('results.json', 'market-recovery-ui-', ()),
    'market-recovery': ('results.json', 'market-closed-bar-repair-', (
        'verified-closed-bar-repair.png', 'unresolved-closed-bar-gap.png',
    )),
    'workspace-timeframe': ('results.json', 'workspace-', ()),
    'desktop-workspace-transport': ('results.json', 'desktop-workspace-', ()),
    'chart-history': ('browser-results.json', 'history-', (
        'unconfigured.png', 'history-line.png', 'history-candles.png',
    )),
    'ubuntu-preview': ('results.json', 'preview-', (
        'unconfigured.png', 'futures-candles.png', 'symbol-search.png', 'stock-data-window.png',
        'stock-line-narrow.png', 'minute-axis-desktop.png', 'minute-axis-narrow.png',
    )),
}


class PublicationError(ValueError):
    """Evidence is unsafe or does not match the current hosted run."""


def prepare_reports(root):
    # Refuse an existing root, including an empty directory or a dangling link.
    try:
        (root / '.reports').mkdir(mode=0o700)
    except FileExistsError as error:
        raise PublicationError('CI verification requires a fresh .reports directory.') from error


def checked_path(root, relative, *, directory=False):
    try:
        return hosted_artifact_path(root, relative, directory=directory)
    except ProjectError as error:
        raise PublicationError(str(error)) from error


def optional_path(root, relative, *, directory=False):
    try:
        return checked_path(root, relative, directory=directory)
    except FileNotFoundError:
        return None


def browser_artifacts(reports, relative, check):
    result_name, test_prefix, screenshots = BROWSER_OUTPUTS[check]
    result = optional_path(reports, f'{relative}/{result_name}')
    if result is not None:
        yield result
    browser = optional_path(reports, f'{relative}/browser', directory=True)
    if browser is None:
        return
    for test in sorted(browser.iterdir()):
        if not test.name.startswith(test_prefix):
            continue
        names = (*screenshots, 'test-failed-1.png')
        if check == 'desktop-workspace-transport' and test.name == FROZEN_CONSUMER_OUTPUT:
            names += ('frozen-consumer-ipc.jsonl', 'error-context.md')
        for name in names:
            path = optional_path(reports, f'{relative}/browser/{test.name}/{name}')
            if path is not None:
                yield path


def copy_file(source, destination, *, sha256=None):
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(source, destination)
        if sha256 is not None and file_digest(destination) != sha256:
            raise PublicationError('Artifact bytes differ from the recorded digest.')
    except (OSError, PublicationError):
        destination.unlink(missing_ok=True)
        raise


def bound_bytes(path, sha256):
    contents = path.read_bytes()
    if sha256 is not None and digest(contents) != sha256:
        raise PublicationError('Artifact bytes differ from the recorded digest.')
    return contents


def write_artifact(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(contents)


def scope_provenance(report, report_sha256, env):
    """Construct the versioned sidecar from fixed Actions step outputs and the verified report."""
    outcome = env.get('SCOPEHUB_SCOPE_OUTCOME')
    if outcome is None or report['ci']['event'] not in {'push', 'pull_request'}:
        return None  # Legacy, scheduled and manual runs have no selector observation.

    selected = env.get('SCOPEHUB_SCOPE_PROFILE')
    raw = env.get('SCOPEHUB_SCOPE_DECISION')
    if outcome != 'success' or not raw or selected not in {'full', *SCOPED_PROFILES}:
        decision = {
            'profile': 'full', 'base': None, 'checkout': None, 'change_count': None,
            'reason_code': 'selector_failed' if outcome == 'failure' else 'selector_output_unavailable',
        }
    else:
        if len(raw) > 1024:
            raise PublicationError('Verification scope decision exceeds the allowed size.')
        try:
            decision = evidence_json(raw.encode('utf-8'))
        except (ValueError, TypeError, RecursionError) as error:
            raise PublicationError('Invalid verification scope decision.') from error
        if not isinstance(decision, dict) or decision.keys() != SCOPE_FIELDS or decision['profile'] != selected:
            raise PublicationError('Invalid verification scope decision fields or profile.')

        base, checkout, count = (decision[key] for key in ('base', 'checkout', 'change_count'))
        if checkout is not None and (not isinstance(checkout, str) or not COMMIT_SHA.fullmatch(checkout)
                                     or checkout != report['ci']['checkout_sha']):
            raise PublicationError('Verification scope checkout differs from the hosted job.')
        if base is not None and (not isinstance(base, str) or not COMMIT_SHA.fullmatch(base)
                                 or base != env.get('SCOPEHUB_SCOPE_BASE') or checkout is None):
            raise PublicationError('Verification scope base differs from the hosted comparison.')
        if count is not None and (type(count) is not int or not 0 <= count <= 2**31 - 1 or base is None):
            raise PublicationError('Invalid verification scope change count.')

        reason = decision['reason_code']
        if selected in SCOPED_PROFILES:
            valid = reason == 'reviewed_changes' and count is not None and count > 0
        else:
            valid = ((reason == 'change_requires_full' and count is not None and count > 0)
                     or (reason == 'no_changes' and count == 0)
                     or (reason == 'comparison_unavailable' and count is None))
        if not valid:
            raise PublicationError('Invalid verification scope reason for the comparison.')

    selection = report.get('selection', {})
    if selection.get('profile') != decision['profile'] or selection.get('task_id') is not None:
        raise PublicationError('Verification scope differs from the executed harness selection.')
    return {'kind': 'scopehub-verification-scope-v1', **decision, 'report_sha256': report_sha256}


def stage_run_observation(root, reports, destination, run, result, source):
    check = result['id']
    relative = f'{run}/{check}.observation.json'
    manifest = checked_path(reports, relative)
    if check == EXTERNAL_CLIENT_CHECK and source != source_identity(root):
        raise PublicationError('External-client evidence does not match the current source inputs.')
    expected = result.get('observation')
    if expected is None:
        raise PublicationError('A passing session check needs a reported observation.')
    contents, observation = capture_run_observation(root, manifest, check, source)
    if expected != observation:
        raise PublicationError('Redacted session evidence differs from the reported observation.')
    write_artifact(destination / relative, contents)


def stage_field_observation(root, reports, destination, result):
    check = result['id']
    directory = 'observations/' + check
    manifest = directory + '/observation.json'
    expected = result['field_observation']
    contents = bound_bytes(checked_path(reports, manifest), expected['observation_sha256'])
    for reference in hosted_field_record(evidence_json(contents)):
        relative = directory + '/' + reference['path']
        copy_file(checked_path(reports, relative), destination / relative, sha256=reference['sha256'])
    (destination / manifest).write_bytes(contents)
    if expected != field_observation(root, check, destination, hosted=True):
        raise PublicationError('Redacted field evidence differs from the reported observation.')


def stage_native_revision_access(reports, destination, run, source, *, required):
    directory = f'{run}/{NATIVE_REVISION_ACCESS}'
    manifest = f'{directory}/observation.json'
    staged_observation = destination / manifest
    artifact_path = checked_path if required else optional_path
    try:
        observation_file = artifact_path(reports, manifest)
        if observation_file is None:
            return
        with observation_file.open('rb') as stream:
            contents = stream.read(NATIVE_REVISION_OBSERVATION_LIMIT + 1)
        if len(contents) > NATIVE_REVISION_OBSERVATION_LIMIT:
            raise PublicationError('Native observation exceeds the size limit.')
        # The hosted report already binds this staged log to the current check.
        observation_sha256 = digest(contents)
        marker = b'native_observation_sha256=' + observation_sha256.encode('ascii')
        with (destination / f'{run}/{NATIVE_REVISION_ACCESS}.log').open('rb') as stream:
            if not any(line.rstrip(b'\r\n') == marker for line in stream):
                raise PublicationError('Native observation differs from the check log.')
        observation = evidence_json(contents)
        if (not isinstance(observation, dict) or observation.get('source_commit') != source['git_head']
                or observation.get('source_working_tree_dirty') is not False):
            raise PublicationError('Native observation differs from the hosted source.')
        if required and observation.get('outcome') != 'passed':
            raise PublicationError('The native observation does not show a passed journey.')
        write_artifact(staged_observation, contents)
        if file_digest(staged_observation) != observation_sha256:
            raise PublicationError('Staged native observation differs from the check log.')
    except (OSError, ValueError, RecursionError) as error:
        staged_observation.unlink(missing_ok=True)
        if required:
            raise PublicationError('A passing native revision access check requires its verified observation.') from error
        print('::warning::Omitted unverified native revision access observation.')
        return

    binary = f'{directory}/scopehub-desktop.exe'
    staged_executable = destination / binary
    try:
        executable = artifact_path(reports, binary)
        if executable is None:
            return
        sha256 = observation.get('binary_sha256')
        if (not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256)
                or not 0 < executable.stat().st_size <= NATIVE_REVISION_BINARY_LIMIT):
            raise PublicationError('Native executable lacks a valid identity or exceeds the size limit.')
        copy_file(executable, staged_executable, sha256=sha256)
    except (OSError, ValueError) as error:
        if required:
            staged_observation.unlink(missing_ok=True)
        # Do not publish if copy_file could not remove an incomplete executable.
        staged_executable.unlink(missing_ok=True)
        if required:
            raise PublicationError('A passing native revision access check requires its verified executable.') from error
        print('::warning::Omitted unverified native revision access executable.')


def stage_candidate(reports, destination, run, report, policy, *, expected):
    candidate = run + '/candidate'
    manifest_path = candidate + '/build-manifest.json'
    source = report['source']
    try:
        contents = bound_bytes(checked_path(reports, manifest_path), expected['manifest_sha256'] if expected else None)
        manifest = evidence_json(contents)
        refs = hosted_candidate_manifest(manifest, source, require_owner=expected is not None)
        installer = manifest['installer']
        if expected is not None and installer['sha256'] != expected['installer_sha256']:
            raise PublicationError('Candidate installer differs from the checked release.')
        relative = candidate + '/' + installer['path']
        copy_file(checked_path(reports, relative), destination / relative, sha256=installer['sha256'])
    except (OSError, ValueError, TypeError, KeyError):
        if expected is not None:
            raise
        print('No verified installer and redacted manifest were available for the failed candidate.')
        return

    complete = True
    for kind, reference in refs[1:]:
        relative = candidate + '/' + reference['path']
        try:
            data = bound_bytes(checked_path(reports, relative), reference['sha256'])
            if kind == 'notice':
                validate_notice(data)
            else:
                hosted_candidate_observation(evidence_json(data), kind, source, installer['sha256'])
        except (OSError, ValueError, TypeError, KeyError):
            if expected is not None:
                raise
            print(f'Omitted unqualified candidate {kind} evidence.')
            complete = False
            continue
        write_artifact(destination / relative, data)

    if complete:
        (destination / manifest_path).write_bytes(contents)
    if expected is not None:
        # The downloaded layout must still pass the same validation as the original run.
        release_artifacts(destination / run, source, policy, expected=expected, hosted=True)


def stage_artifacts(root, destination, env, *, reports=None, lane=False):
    reports = root / '.reports' if reports is None else reports
    latest = optional_path(reports, 'test-report.json')
    if latest is None:
        return False
    contents = latest.read_bytes()
    report = evidence_json(contents)
    validate_model(root, 'HostedHarnessReport', report)
    expected = ci_provenance(report['source'], env, root)
    if not expected or report.get('ci') != expected or expected['checkout_sha'] != env['GITHUB_SHA']:
        raise PublicationError('Report provenance does not match the current hosted job.')
    run_id = report['run_id']
    if not re.fullmatch(r'[a-zA-Z0-9_-][a-zA-Z0-9._-]*', run_id):
        raise PublicationError('Invalid verification run identifier.')
    run = f'runs/{run_id}'
    named_report = checked_path(reports, run + '/test-report.json')
    if named_report.read_bytes() != contents:
        raise PublicationError('The latest and per-run harness reports differ.')

    scope = None if lane else scope_provenance(report, digest(contents), env)
    project = load_project(root)
    native_host = windows_x64(report['environment'])
    destination.mkdir()
    executed = {}
    # The hosted producer logs synthetic inputs and redacted outcomes. The catalog owns check identities.
    for result in report['checks']:
        check = result['id']
        passed = result['status'] == 'passed'
        if (('observation' in result and (check not in RUN_OBSERVATION_CHECKS or not passed))
                or ('field_observation' in result and (check not in FIELD_ACTIONS or not passed))):
            raise PublicationError('The check has an unexpected observation.')
        if 'log' not in result:
            continue
        catalog_check = project['checks'].get(check, {})
        if catalog_check.get('status') != 'implemented' or check in executed:
            raise PublicationError('A check log is absent from the active catalog or duplicated.')
        if (check == NATIVE_REVISION_ACCESS and passed
                and catalog_check['platforms'] == 'windows-x64' and not native_host):
            raise PublicationError(f'A passing {check} check requires Windows x64.')
        relative = f'{run}/{check}.log'
        if result['log'] != '.reports/' + relative:
            raise PublicationError('Check log is outside the current verification run.')
        log = checked_path(reports, relative)
        if check in PRIVATE_CHECK_LOGS:
            data = bound_bytes(log, result['log_sha256'])
            if data != redacted_check_log(result['exit_code']):
                raise PublicationError('A private check log contains more than its redacted exit status.')
            write_artifact(destination / relative, data)
        else:
            copy_file(log, destination / relative, sha256=result['log_sha256'])
        executed[check] = result['status']
        if passed:
            if check in RUN_OBSERVATION_CHECKS:
                stage_run_observation(root, reports, destination, run, result, report['source'])
            elif check in FIELD_ACTIONS:
                try:
                    stage_field_observation(root, reports, destination, result)
                except LocalFieldObservation:
                    print(f'Omitted local-only field observation: {check}.')
    if 'integration_validation' in report and report['integration_validation'] != integration_validation(report['checks']):
        raise PublicationError('The integration summary differs from the checked observations.')

    native_status = executed.get(NATIVE_REVISION_ACCESS)
    if native_status == 'passed' or (native_status is not None and native_host):
        stage_native_revision_access(reports, destination, run, report['source'], required=native_status == 'passed')
    browser_roots = {'chart-history': f'chart-history/{run}', 'ubuntu-preview': f'ubuntu-preview/{run_id}'}
    for check in BROWSER_OUTPUTS:
        if check in executed:
            directory = browser_roots.get(check, f'{run}/{check}')
            for path in browser_artifacts(reports, directory, check):
                copy_file(path, destination / path.relative_to(reports))
    if 'chart-history' in executed:
        relative = browser_roots['chart-history']
        summary = optional_path(reports, relative + '/summary.json')
        if summary is not None:
            copy_file(summary, destination / relative / 'summary.json')
            copy_file(destination / relative / 'summary.json', destination / 'chart-history/latest.json')
    candidate = report.get('candidate_artifacts')
    release_check_passed = executed.get('release-artifacts') == 'passed'
    if (candidate is not None and not isinstance(candidate, dict)) or release_check_passed != (candidate is not None):
        raise PublicationError('Candidate acceptance evidence must match the release artifact check outcome.')
    attempted_release = (report.get('selection', {}).get('profile') == 'release'
                         and report['environment']['system'] == 'Windows'
                         and report['status'] in {'failed', 'blocked'}
                         and {'windows-installation', 'runtime-stability'}.intersection(executed))
    if 'release-artifacts' in executed or attempted_release:
        stage_candidate(reports, destination, run, report, project['catalog']['desktop_performance'],
                        expected=candidate)

    if scope is not None:
        write_artifact(destination / SCOPE_FILE, json_bytes(scope))
    (destination / 'test-report.json').write_bytes(contents)
    (destination / run / 'test-report.json').parent.mkdir(parents=True, exist_ok=True)
    (destination / run / 'test-report.json').write_bytes(contents)
    return True


def validate_windows_lane(project, report, source, ci, selected, lane, profile):
    check_ids = [check['id'] for check in project['catalog']['checks']]
    if (report['ci'] != ci or report['source'] != source or report['source_end'] != source
            or not report['source_unchanged'] or not report['project_unchanged']
            or report['project_definition_sha256'] != project_definition_hash(project)
            or report['task_definitions'] != {key: task_definition_hash(task) for key, task in project['tasks'].items()}
            or not windows_x64(report['environment'])):
        raise PublicationError(f'Windows {lane} lane has another checkout, run, platform or project definition.')
    if (report['selection'] != {'profile': profile, 'task_id': None, 'checks': sorted(selected)}
            or [row['id'] for row in report['checks']] != check_ids
            or report['native_requirement'] != {'requested': False, 'satisfied': True}):
        raise PublicationError(f'Windows {lane} lane has a different selection or catalog order.')
    python = report['environment']['python_executable']
    for row in report['checks']:
        key = row['id']
        check = project['checks'][key]
        command = [python if arg == '{python}' else arg for arg in check['command'] or []]
        if row['command'] != command:
            raise PublicationError(f'Windows {lane} lane changed the command for {key}.')
        if key not in selected or check['status'] != 'implemented':
            reasons = {'not_selected'} if key not in selected else {
                'not_implemented' if check['status'] == 'planned' else 'retired', 'earlier_failure',
            }
            if (row['status'] != 'blocked' or row.get('reason_code') not in reasons
                    or {'log', 'log_sha256', 'exit_code'}.intersection(row)):
                raise PublicationError(f'Windows {lane} lane has an unexpected result for {key}.')
        elif row['status'] == 'passed' and (row.get('reason_code') or duration(row.get('duration_seconds')) is None):
            raise PublicationError(f'Windows {lane} lane has an incomplete passing result for {key}.')
    if profile in SCOPED_PROFILES:
        statuses = {row['status'] for row in report['checks'] if row['id'] in selected}
        expected = 'failed' if 'failed' in statuses else 'passed' if statuses == {'passed'} else 'blocked'
        if report['status'] != expected:
            raise PublicationError(f'Windows {lane} lane summary differs from its selected check results.')


def matching_lane_timing(incoming, report):
    timing_file = optional_path(incoming, TIMING_FILE)
    if not timing_file:
        return {}
    try:
        timing = evidence_json(timing_file.read_bytes())
        if not isinstance(timing, dict) or not isinstance(timing.get('cache'), str):
            return {}
        sample = report_sample(report, cache=timing['cache'])
        # Require every projected field and preserve JSON types, including false versus zero.
        projected = {key: timing[key] for key in sample}
        if json.dumps(projected, sort_keys=True, allow_nan=False) == json.dumps(sample, sort_keys=True):
            return timing
    except (OSError, KeyError, ValueError, RecursionError):
        return {}
    return {}


def collect_windows_lanes(root, downloads, project, source, ci, selected, env, *, profile=None):
    """Recheck the event checkout and import only current, digest-checked lane outputs."""
    checkout = source['git_head']
    _, head, _ = ci_event_checkout(root, checkout, env)
    if ci['head_sha'] != head:
        raise PublicationError('Windows lane provenance differs from the event head.')
    if profile:
        base = ci_base(root, checkout, env)
        require_ancestor(root, base, checkout)
    single_lane = profile is not None and profile != 'product'
    names = ('core',) if single_lane else WINDOWS_LANES
    prefix = 'verification-windows-' + ci['run_attempt'] + '-'
    expected_names = {prefix + lane for lane in names}
    if not downloads.is_dir() or {path.name for path in downloads.iterdir()} != expected_names:
        raise PublicationError('Missing or unexpected Windows lane artifacts. Rerun all jobs for this attempt.')

    reports = root / '.reports'
    run_id = windows_lanes_run_id(ci)
    rows = {}
    started = []
    caches = {}
    with tempfile.TemporaryDirectory(prefix='scopehub-windows-', dir=env.get('RUNNER_TEMP')) as directory:
        for lane in names:
            incoming = checked_path(downloads, prefix + lane, directory=True)
            staged = Path(directory) / lane
            if not stage_artifacts(root, staged, env, reports=incoming, lane=not single_lane):
                raise PublicationError(f'Windows {lane} lane has no finalized report.')
            report = evidence_json((staged / 'test-report.json').read_bytes())
            lane_selection = selected if single_lane else windows_lane_checks(selected, lane)
            validate_windows_lane(project, report, source, ci, lane_selection, lane, profile if single_lane else f'ci-windows-{lane}')
            if single_lane and report['status'] == 'passed' and env.get('SCOPEHUB_WINDOWS_LANE_RESULT') != 'success':
                raise PublicationError('The scoped Windows lane job did not succeed.')
            if lane == 'core':
                core = report
            if not single_lane:
                if (report['run_id'] != run_id or report['environment']['python_executable'] !=
                        core['environment']['python_executable']):
                    raise PublicationError(f'Windows {lane} lane has another report identity or Python executable.')
                started.append(datetime.fromisoformat(report['generated_at']).timestamp() - report['timing']['elapsed_seconds'])
                rows.update((row['id'], row) for row in report['checks'] if lane == 'core' or row['id'] in lane_selection)
            for file in staged.rglob('*'):
                if file.is_file() and (single_lane or file.name != 'test-report.json'):
                    relative = file.relative_to(staged)
                    if (reports / relative).exists():
                        raise PublicationError('Windows lane evidence paths overlap.')
                    copy_file(file, reports / relative)
            timing = matching_lane_timing(incoming, report)
            caches[lane] = timing.get('cache', 'unknown')
            if lane == 'core' and (generator := timing.get('generated_contracts')):
                write_artifact(reports / WINDOWS_GENERATOR_SAMPLE, json_bytes(generator))
    if output := env.get('GITHUB_OUTPUT'):
        with Path(output).open('a', encoding='utf-8') as stream:
            cache = caches['core'] if single_lane else windows_aggregate_cache(caches)
            stream.write(f'cache={cache}\n')
            if not single_lane:
                stream.write(f'windows_caches={json.dumps(caches, sort_keys=True)}\n')
    if single_lane:
        return core, 0
    core['checks'] = [rows[check['id']] for check in project['catalog']['checks']]
    (reports / 'runs' / run_id).mkdir(parents=True, exist_ok=True)
    return core, max(0, datetime.now(timezone.utc).timestamp() - min(started))


def stage_timing(destination, env, *, has_report):
    if has_report:
        report = evidence_json((destination / 'test-report.json').read_bytes())
    else:
        report = {
            'environment': {'system': env.get('RUNNER_OS'), 'machine': env.get('RUNNER_ARCH')},
            'ci': {
                'repository': env.get('GITHUB_REPOSITORY'), 'run_id': env.get('GITHUB_RUN_ID'),
                'run_attempt': env.get('GITHUB_RUN_ATTEMPT'), 'event': env.get('GITHUB_EVENT_NAME'),
                'head_sha': env.get('SCOPEHUB_SOURCE_HEAD'), 'checkout_sha': env.get('GITHUB_SHA'),
            },
        }
    sample = report_sample(report, cache=env.get('SCOPEHUB_TIMING_CACHE'))
    if has_report:
        if raw_caches := env.get('SCOPEHUB_TIMING_WINDOWS_CACHES'):
            try:
                caches = json.loads(raw_caches)
                if windows_aggregate_cache(caches) != sample['cache']:
                    raise ValueError('Producer states differ from the aggregate cache state.')
            except ValueError as error:
                raise PublicationError('Invalid Windows cache observations.') from error
            sample['windows_caches'] = caches
        if 'SCOPEHUB_WINDOWS_LANE_RESULT' in env:
            observed = optional_path(ROOT / '.reports', WINDOWS_GENERATOR_SAMPLE)
            comparison = evidence_json(observed.read_bytes()) if observed else None
        else:
            comparison = generated_contracts_sample(report, ROOT, env)
        if comparison:
            sample['generated_contracts'] = comparison
    timing_path = destination.parent / TIMING_FILE
    timing_path.write_bytes(json_bytes(sample))
    if has_report:
        copy_file(timing_path, destination / TIMING_FILE)
    return timing_path, sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'stage', 'stage-windows-lane'])
    args = parser.parse_args()
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        parser.exit(1, 'CI artifact handling requires a hosted verification job.\n')
    try:
        if args.action == 'prepare':
            prepare_reports(ROOT)
            return
        destination = Path(tempfile.mkdtemp(prefix='scopehub-ci-', dir=os.environ['RUNNER_TEMP'])) / 'verification'
        has_report = stage_artifacts(ROOT, destination, os.environ, lane=args.action == 'stage-windows-lane')
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
            if has_report:
                output.write(f'path={destination}\n')
                output.flush()
            try:
                timing_path, sample = stage_timing(destination, os.environ, has_report=has_report)
                output.write(f'timing_path={timing_path}\n')
            except (OSError, ValueError, TypeError, KeyError) as error:
                print(f'::warning::Verification timing artifact unavailable ({type(error).__name__}).')
            else:
                if summary := os.environ.get('GITHUB_STEP_SUMMARY'):
                    try:
                        with open(summary, 'a', encoding='utf-8') as summary_file:
                            summary_file.write(job_summary(sample))
                    except (OSError, ValueError, TypeError, KeyError) as error:
                        print(f'::warning::Verification timing summary unavailable ({type(error).__name__}).')
        if not has_report:
            print('No finalized harness report is available for artifact publication.')
    except PublicationError as error:
        parser.exit(1, str(error) + '\n')
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(1, f'Could not prepare CI evidence for publication ({type(error).__name__}).\n')


if __name__ == '__main__':
    main()
