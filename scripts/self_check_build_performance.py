#!/usr/bin/env python3
"""Check optional build workers and Gradle compile-only cache with invalid candidates."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from run_nonjava_verification_replay_matrix import _docker_gradle_cache_args
import run_java_sample_matrix as java_matrix


def run(cmd, cwd, env=None, expected=0):
    p = subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True)
    assert p.returncode == expected, (cmd, p.returncode, p.stdout[-3000:], p.stderr[-3000:])
    return p.stdout + p.stderr


def check_commands():
    java = yaml.safe_load((ROOT/'docker/java-refactor-delivery/projects.java.docker.yaml').read_text())['projects']
    python = yaml.safe_load((ROOT/'runtime/python/smell_core/defaults/projects.runtime-overrides.yaml').read_text())['projects']
    for p in java:
        if 'mvn' in p['build']['script']:
            assert '${SMELL_BUILD_JOBS:+-T $SMELL_BUILD_JOBS}' in p['build']['script']
            assert 'SMELL_BUILD_JOBS' not in p['test']['script']
        if './gradlew' in p['build']['script']:
            assert 'SMELL_GRADLE_CACHE_ARGS' in p['build']['script']
            assert 'SMELL_GRADLE_CACHE_ARGS:---no-build-cache' in p['test']['script']
            assert '--parallel' not in p['test']['script']
            assert 'clean test' in p['test']['script']
    for p in python:
        if '/python/' in p['root']:
            assert '-m compileall -q -j "${SMELL_BUILD_JOBS:-1}"' in p['build']['script']
            assert 'SMELL_BUILD_JOBS' not in p['test']['script']
    a = _docker_gradle_cache_args(image='example:one', canonical_project_root='/opt/projects/demo')
    b = _docker_gradle_cache_args(image='example:two', canonical_project_root='/opt/projects/demo')
    c = _docker_gradle_cache_args(image='example:one', canonical_project_root='/opt/projects/other')
    assert a != b and a != c and '--network' not in a
    assert all(x not in ' '.join(a) for x in ['.m2', 'target/', 'test-results', 'verification-slots'])
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        launcher = root/'gradlew'
        launcher.write_text('#!/usr/bin/env python3\nimport sys,json\nprint(json.dumps(sys.argv[1:]))\n')
        launcher.chmod(0o755)
        project = next(p for p in java if './gradlew' in p['build']['script'])
        env = {k:v for k,v in os.environ.items() if k not in ['SMELL_BUILD_JOBS','SMELL_GRADLE_CACHE_ARGS']}
        baseline = json.loads(run(['bash','-ec',project['test']['script']],root,env))
        assert '--no-build-cache' in baseline and not any(x.startswith('--max-workers') for x in baseline)
        env.update(SMELL_BUILD_JOBS='2', SMELL_GRADLE_CACHE_ARGS='--build-cache --init-script=/cache.gradle')
        build = json.loads(run(['bash','-ec',project['build']['script']],root,env))
        test = json.loads(run(['bash','-ec',project['test']['script']],root,env))
        assert '--parallel' in build and '--max-workers=2' in build
        assert '--build-cache' in test and '--no-build-cache' not in test
        assert '--parallel' not in test and test[-2:] == ['clean','test']


def check_python():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for jobs in (1, 2):
            work = root/str(jobs);work.mkdir()
            for i in range(20): (work/f'm{i}.py').write_text(f'def value():\n    return {i}\n')
            run([sys.executable,'-m','compileall','-q','-j',str(jobs),str(work)],root)
            run([sys.executable,'-c','import m19; assert m19.value() == 19'],work)
            invalid = root/f'{jobs}-invalid'
            shutil.copytree(work, invalid, ignore=shutil.ignore_patterns('__pycache__'))
            (invalid/'m19.py').write_text('def value(:\n    return 19\n')
            run([sys.executable,'-m','compileall','-q','-j',str(jobs),str(invalid)],root,expected=1)


def check_matrix_forwarding():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root/'logs').mkdir()
        args = argparse.Namespace(
            run_root=root, repo_root=ROOT, projects_manifest=ROOT/'docker/java-refactor-delivery/projects.java.docker.yaml',
            resume=False, api_key_env='UNUSED_TEST_KEY', project_full_jobs=2,
            image='example:latest', image_id='sha256:fixture', build_jobs=2, shared_gradle_cache=True,
            model='unused', base_url='http://unused.invalid', sample_deadline=30,
            final_verify_reserve=10, max_smell_verify_cycles=3,
        )
        selected = {'index':'1','smell':'dead_code','sample_id':'10',
                    'project_name':'fixture','run_verification_mode':'project_full'}
        with patch.object(java_matrix.subprocess, 'run', return_value=subprocess.CompletedProcess([],0)) as invoke:
            java_matrix.run_one(args,selected,'cache-check')
        command = invoke.call_args.args[0]
        assert 'SMELL_BUILD_JOBS=2' in command
        assert 'SMELL_GRADLE_CACHE_DIR=/var/cache/refactoragent/gradle-build' in command
        assert command.index('SMELL_BUILD_JOBS=2') < command.index(args.image)
        assert _docker_gradle_cache_args(image=args.image_id,canonical_project_root='fixture')[1] in command
        args.build_jobs=None;args.shared_gradle_cache=False
        with patch.object(java_matrix.subprocess, 'run', return_value=subprocess.CompletedProcess([],0)) as invoke:
            java_matrix.run_one(args,selected,'default-check')
        assert not any('SMELL_BUILD_JOBS' in arg or 'SMELL_GRADLE_CACHE' in arg for arg in invoke.call_args.args[0])


def check_gradle(executable: str):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp);cache = root/'compile-cache'
        env = {**os.environ,'SMELL_GRADLE_CACHE_DIR':str(cache)}
        logs = {}
        for name, value, code in [('cold',1,0),('warm',1,0),('changed',2,1)]:
            p = root/name;p.mkdir();(p/'src/main/java').mkdir(parents=True)
            (p/'settings.gradle').write_text("rootProject.name = 'cache-witness'\n")
            (p/'build.gradle').write_text('''plugins { id 'java' }
tasks.register('verifyBehavior', JavaExec) {
    dependsOn classes
    classpath = sourceSets.main.runtimeClasspath
    mainClass = 'Witness'
    outputs.file(layout.buildDirectory.file('validation.txt'))
    doLast { layout.buildDirectory.file('validation.txt').get().asFile.text = 'executed' }
}
''')
            (p/'src/main/java/Witness.java').write_text('public class Witness { static int value() { return '+str(value)+'; } public static void main(String[] args) { if (value() != 1) throw new AssertionError("changed behavior"); System.out.println("VERIFICATION_EXECUTED"); } }\n')
            logs[name] = run([executable,'--offline','--no-daemon','--console=plain','--max-workers=2','--parallel','--build-cache','--init-script',str(ROOT/'runtime/gradle/compile-cache.gradle'),'clean','verifyBehavior'],p,env,code)
            if code == 0:
                assert 'VERIFICATION_EXECUTED' in logs[name]
                assert (p/'build/validation.txt').read_text() == 'executed'
                assert 'verifyBehavior FROM-CACHE' not in logs[name]
        assert 'compileJava FROM-CACHE' in logs['warm'], logs['warm']
        assert 'compileJava FROM-CACHE' not in logs['changed'], logs['changed']
        assert 'changed behavior' in logs['changed'], logs['changed']
        print(json.dumps({'gradle_cache_hit':True,'verification_reran':True,'changed_behavior_rejected':True}))


def main():
    parser = argparse.ArgumentParser();parser.add_argument('--gradle');args=parser.parse_args()
    check_commands();check_python();check_matrix_forwarding()
    if args.gradle:check_gradle(shutil.which(args.gradle) or args.gradle)
    print('build performance self-check: PASS defaults retained; compilation workers opt-in; tests not parallelized')

if __name__ == '__main__':main()
