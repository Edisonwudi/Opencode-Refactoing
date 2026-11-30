#!/usr/bin/env python3
"""Exercise native failure feedback through the guard; preserve unrelated paths."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import copy
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'runtime/python'))
from smell_core import guards
from smell_core.config import CommandConfig
from smell_core.resolution_plan import build_resolution_plan, build_source_guard_feedback

LOG = '''1/3 Test #1: PublicHeaders ........***Failed 0.02 sec
Includes are not in sorted order!
      Start 2: FailureReporting
2/3 Test #2: FailureReporting ........ Passed 0.01 sec
      Start 3: MoreTests
3/3 Test #3: MoreTests ........ Passed 0.01 sec
67% tests passed, 1 tests failed out of 3
The following tests FAILED:
  1 - PublicHeaders (Failed)
'''


def config(language, smell):
    return SimpleNamespace(
        language=language, smell=smell, project_root=ROOT, dataset_root=ROOT, cwd=ROOT,
        env={}, defaults=SimpleNamespace(run_build=False, run_tests=True, shell_timeout=30),
        build=CommandConfig(), test=CommandConfig(command='test-command'), sample_test=CommandConfig(),
        verification_mode='project_full', verification_command_source='project_manifest',
        build_source='', test_source='project_manifest', sample_test_source='',
        sample_test_location='', sample_test_command='',
    )


def command_result(module, log=LOG, status='fail'):
    returncode = 0 if status == 'ok' else 124 if status == 'timeout' else 8
    return {
        **module._summarize_command_output(log, label='test', returncode=returncode),
        'success': status == 'ok', 'status': status, 'returncode': returncode, 'output': log,
    }


def replay(module, language, smell, log=LOG, status='fail'):
    result = command_result(module, log, status)
    # Only the external command is substituted. Scope dispatch and failure
    # construction run through the production guard.
    with patch.object(module, '_run_command_config', return_value=copy.deepcopy(result)), \
         patch.object(module, 'validate_java_strict_verification_contract', return_value=[]):
        return module.run_build_test_guard(config(language, smell))


def main():
    failed_row_log = "\n".join([
        "PASSED-IGNORED 42: 'Expected Failure scenario'",
        "PASS failure_name: expected error handled",
        "FAIL request_validation: wrong error result",
        "FAIL request_validation: wrong error result",
        "FAILED output_state: writes lost on early return",
    ])
    result = replay(guards, 'c', 'feature_envy', failed_row_log)
    assert not result['success'] and result['details']['test']['returncode'] == 8
    assert result['details']['test']['output'] == failed_row_log
    assert result['message'] == (
        'Tests failed. FAIL request_validation: wrong error result | '
        'FAILED output_state: writes lost on early return'
    )
    command = command_result(guards, 'FAIL output_state: exit 1\nadditional details')
    command['summary_text'] = 'output state was committed only on success'
    with patch.object(guards, '_run_command_config', return_value=command):
        detailed = guards.run_build_test_guard(config('c', 'feature_envy'))
    assert 'FAIL output_state' in detailed['message']
    assert 'committed only on success' in detailed['message']
    for language in ['java', 'python', 'c', 'cpp']:
        for smell in ['feature_envy', 'long_method', 'data_clumps', 'dead_code', 'mysterious_name',
                      'god_class', 'nested_complexity', 'long_parameter_list', 'switch_statements',
                      'code_clone_type1', 'refused_bequest']:
            if (language, smell) != ('c', 'feature_envy'):
                assert replay(guards, language, smell, failed_row_log)['details']['test'] == command_result(guards, failed_row_log)
    for status in ['ok', 'timeout', 'skipped']:
        assert replay(guards, 'c', 'feature_envy', failed_row_log, status)['details']['test'] == command_result(guards, failed_row_log, status)
    assert not guards._extract_c_test_failure_rows('PASS: Failure expected\nPASSED-IGNORED 42: FAILURE\nFailureReporting passed')
    for language in ['java', 'python', 'c', 'cpp']:
        for relocated in [False, True]:
            metrics = {
                'ok': True, 'finding_present': True,
                'detector_profile': {'language': language},
                'expected_receiver_type': 'context', 'exact_relocation_detected': relocated,
                'guard_receiver_access': 20, 'guard_receiver_access_passing_max': 3,
                'guard_receiver_access_required_reduction': 17,
            }
            plan = build_resolution_plan('feature_envy', finding_contract={}, baseline_metrics=metrics)
            assert ('Guard-reported current region' in plan['next_action']) == (language == 'c' and relocated)
            assert ('Move behavior, not receiver storage' in plan['next_action']) == (language == 'c')
            assert ('substantial complete operation' in plan['next_action']) == (language == 'c')
            assert ('ratio route is a current-snapshot estimate' in plan['next_action']) == (language == 'c')
            assert not plan['resolved']
    large_metrics = {
        'ok': True, 'finding_present': True,
        'detector_profile': {'language': 'c'},
        'expected_receiver_type': 'context',
        'guard_receiver_access': 120, 'guard_receiver_access_passing_max': 3,
        'guard_receiver_access_required_reduction': 117,
    }
    large_plan = build_resolution_plan('feature_envy', finding_contract={}, baseline_metrics=large_metrics)
    assert 'Move behavior, not receiver storage' in large_plan['next_action']
    assert 'substantial complete operation' in large_plan['next_action']
    cluster = {
        'file': 'src/worker.c', 'begin_line': 41, 'end_line': 43,
        'receiver': 'context', 'access_count': 6,
        'members': ['ready', 'buffer'],
    }
    clustered_metrics = {
        **large_metrics,
        'receiver_access_worklist': [cluster],
    }
    clustered_plan = build_resolution_plan(
        'feature_envy', finding_contract={}, baseline_metrics=clustered_metrics
    )
    assert clustered_plan['worklist'][0]['access_count'] == 6
    assert clustered_plan['worklist'][0]['members'] == ['ready', 'buffer']
    assert '6 receiver access(es) via ready, buffer' in clustered_plan['next_action']
    bounded_feedback = build_source_guard_feedback(
        guard_results=[{
            'success': False, 'type': 'feature_envy',
            'message': 'finding remains', 'details': {'reason': 'FINDING_REMAINS'},
        }],
        resolution_plan=clustered_plan,
        source_guard_passed=False,
    )
    assert len(bounded_feedback['next_action']) <= 512
    assert '6 receiver access(es) via ready, buffer' in bounded_feedback['next_action']
    for language in ['java', 'python', 'cpp']:
        unrelated_plan = build_resolution_plan(
            'feature_envy', finding_contract={},
            baseline_metrics={
                **clustered_metrics,
                'detector_profile': {'language': language},
            },
        )
        assert 'access_count' not in unrelated_plan['worklist'][0]
        assert 'members' not in unrelated_plan['worklist'][0]
        assert '6 receiver access(es)' not in unrelated_plan['next_action']
    small_metrics = {**large_metrics, 'guard_receiver_access': 7,
                     'guard_receiver_access_required_reduction': 4}
    small_plan = build_resolution_plan('feature_envy', finding_contract={}, baseline_metrics=small_metrics)
    assert 'endgame-sized residual gap' in small_plan['next_action']
    assert 'undo only that worsening edit' in small_plan['next_action']
    assert 'Move behavior, not receiver storage' in small_plan['next_action']
    resolved_metrics = {**small_metrics, 'finding_present': False,
                        'target_smell_present': False}
    resolved_plan = build_resolution_plan('feature_envy', finding_contract={}, baseline_metrics=resolved_metrics)
    assert 'whole symbol family in one edit' in resolved_plan['next_action']
    assert 'first failed behavior' in resolved_plan['next_action']
    assert 'same-subsystem test as environmental' in resolved_plan['next_action']
    assert 'persistent fields to another struct' in resolved_plan['next_action']
    assert 'repeat project verification without a production edit' in resolved_plan['next_action']
    assert 'linked full build log' in resolved_plan['next_action']
    assert 'undefined-reference diagnostics' in resolved_plan['next_action']
    assert 'one helper per branch or case' in large_plan['next_action']
    assertion_log = "\n".join([
        "PASSED-IGNORED 42: 'Expected Failure scenario'",
        "worker: buffer.c:18: append: Assertion `buffer->ready' failed.",
        "Aborted (core dumped)",
        "worker: buffer.c:18: append: Assertion `buffer->ready' failed.",
        "test 0043...[FailureReporting] OK",
    ])
    result = replay(guards, 'c', 'feature_envy', assertion_log)
    assert not result['success'] and result['details']['test']['returncode'] == 8
    assert "buffer->ready" in result['message'] and 'PASSED' not in result['message']
    assert len(result['details']['test']['failure_highlights']) == 1
    for language in ['java', 'python', 'c', 'cpp']:
        for smell in ['feature_envy', 'long_method', 'data_clumps', 'dead_code', 'mysterious_name',
                      'god_class', 'nested_complexity', 'long_parameter_list', 'switch_statements',
                      'code_clone_type1', 'refused_bequest']:
            if (language, smell) == ('c', 'feature_envy'):
                continue
            assert replay(guards, language, smell, assertion_log)['details']['test'] == command_result(guards, assertion_log)
    for status in ['ok', 'timeout', 'skipped']:
        result = replay(guards, 'c', 'feature_envy', assertion_log, status)
        assert result['details']['test'] == command_result(guards, assertion_log, status)
    assert not guards._extract_c_assertion_failures('test 0043...[Assertion failed example] OK')
    assert not guards._extract_c_assertion_failures('FAILED tests/test_api.py::test_name - AssertionError')
    assert guards._extract_c_assertion_failures('Assertion failed: (ready), function append, file buffer.c, line 18.')
    for language in ['c', 'cpp']:
        result = replay(guards, language, 'feature_envy')
        assert not result['success']
        assert 'Includes are not in sorted order!' in result['message']
        assert 'Passed' not in result['message']
        assert result['details']['test']['returncode'] == 8
    count = 0
    for language in ['java', 'python', 'c', 'cpp']:
        for smell in ['feature_envy', 'long_method', 'data_clumps', 'dead_code', 'mysterious_name',
                      'god_class', 'nested_complexity', 'long_parameter_list', 'switch_statements',
                      'code_clone_type1', 'refused_bequest']:
            if language in ['c', 'cpp'] and smell == 'feature_envy':
                continue
            result = replay(guards, language, smell)
            assert result['details']['test'] == command_result(guards)
            count += 1
    for status in ['timeout', 'skipped']:
        assert replay(guards, 'cpp', 'feature_envy', status=status)['details']['test'] == command_result(guards, status=status)
    passed = replay(guards, 'cpp', 'feature_envy', status='ok')
    assert passed['success'] and passed['details']['test'] == command_result(guards, status='ok')
    assert not guards._extract_ctest_failure_highlights('1/1 Test #1: FailureReporting ... Passed 0.01 sec')
    assert not guards._extract_ctest_failure_highlights('example.Test > fails FAILED\njava.lang.AssertionError: mismatch')
    assert not guards._extract_ctest_failure_highlights('FAILED tests/test_api.py::test_name - AssertionError')
    block = '1/2 Test #1: Assertions ...***Failed 0.01 sec\n' + 'expected failure\n' * 40 + 'unexpected exception: wrong configuration\n1 assertion failed\nStart 2: Next\n'
    assert 'wrong configuration' in ' '.join(guards._extract_ctest_failure_highlights(block))
    assert 'expected failure' not in guards._extract_ctest_failure_highlights(block)[0]
    print(f'Feature Envy CTest feedback: PASS; {count} unrelated language/smell paths unchanged')


if __name__ == '__main__':
    main()
