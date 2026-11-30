#!/usr/bin/env python3
"""Replay frozen Java Feature Envy diffs with old/new lineage on one Guard runtime.

Inventory rows: path (historical sample folder), project, files, location.
Baseline directory: project/relative-source-path. No model or build/test execution.
"""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'runtime/python'))
from smell_core.java.target_guard import capture_java_target_guard, evaluate_java_target_guard
from smell_core.java import target_semantic_guards as semantic
from smell_core.guard_scope import GuardVerificationScope
from smell_core.location import parse_location_descriptor


def write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False))


def replay(row, baseline_root, out):
    out.mkdir(parents=True, exist_ok=False)
    project = out / 'project'
    project.mkdir()
    original = ROOT / row['path']
    diff = (original / 'diff.patch').read_text()
    if not diff.strip():
        return {'replayed': False, 'reason': 'empty_diff'}
    for relative in row['files']:
        source = baseline_root / row['project'] / relative
        if source.exists():
            dest = project / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
    # Compare recorded Git blob IDs; patch applicability alone is insufficient
    # to establish that a historical diff has the same source baseline.
    for block in diff.split('diff --git ')[1:]:
        name = re.match(r'a/(.+) b/', block).group(1)
        index = re.search(r'^index ([0-9a-f]+)\.\.', block, re.M)
        if not index:
            return {'replayed': False, 'reason': 'missing_blob_provenance'}
        old = index.group(1)
        if set(old) == {'0'}:
            continue
        file = project / name
        if not file.exists():
            return {'replayed': False, 'reason': 'missing_baseline', 'file': name}
        blob = subprocess.check_output(['git', 'hash-object', str(file)], text=True).strip()
        if not blob.startswith(old):
            return {'replayed': False, 'reason': 'baseline_blob_mismatch', 'file': name}
    for command in (['git', 'init', '-q'], ['git', 'add', '.'],
                    ['git', '-c', 'user.name=replay', '-c', 'user.email=replay@example.invalid', 'commit', '-qm', 'baseline']):
        subprocess.run(command, cwd=project, check=True, capture_output=True)
    target = row['location'].split(':')[0]
    sample = json.loads((original / 'sample.json').read_text())
    selector = json.loads(sample.get('target_context_json') or '{}')
    config = SimpleNamespace(project_root=project, smell='feature_envy',
        locations=[parse_location_descriptor(row['location'], project)], target_context=selector,
        guard_contract={}, guard_scope=GuardVerificationScope(changed_files=(), changed_production_files=(),
            target_files=(target,), analysis_files=(target,)))
    baseline = capture_java_target_guard(config)
    write(out / 'baseline.json', baseline)
    if not baseline.get('ok') or not baseline.get('target_smell_present'):
        return {'replayed': False, 'reason': 'baseline_guard_unavailable'}
    applied = subprocess.run(['git', 'apply', str((original / 'diff.patch').resolve())], cwd=project, capture_output=True, text=True)
    if applied.returncode:
        return {'replayed': False, 'reason': 'patch_failed', 'error': applied.stderr}
    files = tuple(sorted(p for p in row['files'] if p.endswith('.java')))
    config.guard_contract = baseline
    config.guard_scope = GuardVerificationScope(changed_files=files, changed_production_files=files,
        target_files=(target,), analysis_files=(target,), baseline_commit='HEAD')
    resolver = semantic.resolve_project_declaration_lineage
    def old_resolver(*args, **kwargs):
        kwargs['paired_scope'] = False
        return resolver(*args, **kwargs)
    with patch.object(semantic, 'resolve_project_declaration_lineage', old_resolver):
        old = evaluate_java_target_guard(config)
    new = evaluate_java_target_guard(config)
    write(out / 'old.json', old)
    write(out / 'new.json', new)
    def summary(result):
        return {key: result.get(key) for key in ('ok', 'target_missing', 'target_smell_present', 'guard_violations', 'witness')}
    return {'replayed': True, 'old': summary(old), 'new': summary(new), 'changed': old != new}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inventory', type=Path, required=True)
    parser.add_argument('--baselines', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    rows = json.loads(args.inventory.read_text())
    results = []
    for index, row in enumerate(rows):
        result = replay(row, args.baselines.resolve(), args.output.resolve() / f'{index:02d}')
        results.append({**row, **result})
        write(args.output / 'results.json', results)
        print(index, row['project'], row['id'], result.get('reason', 'changed' if result.get('changed') else 'same'), flush=True)


if __name__ == '__main__':
    main()
