#!/usr/bin/env python3
"""Real GumTree checks for Java moves with receiver baseline context."""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'runtime/python'))
from smell_core.java import semantic_detector as semantic
from smell_core.lineage import DeclarationIdentity, resolve_declaration_lineage_from_sources


def resolve(before, after):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        def declarations(files):
            for path, text in files.items():
                (root / path).write_text(text)
            model = semantic.build_scoped_project_model(root, tuple(sorted(files)), '')
            return tuple(DeclarationIdentity('java', m.file, m.method_name, m.owner_qualified_name,
                         tuple(m.parameter_types), m.begin_line, m.end_line) for m in model.methods)
        frozen = next(d for d in declarations(before) if d.name == 'target')
        current = declarations(after)
        return resolve_declaration_lineage_from_sources(frozen, baseline_source=before['Source.java'],
            baseline_sources=before, current_sources=after, current_declarations=current)


def main():
    before = {
        'Source.java': '''class Source {
 int target(int x) {
  int a = x + 10;
  int b = x * 30;
  return a + b;
 }
}''',
        'Receiver.java': '''class Receiver {
 int existing(int x) {
  int a = x + 10;
  return a;
 }
}''',
    }
    moved = ''' int moved(int x) {
  int a = x + 10;
  int b = x * 30;
  return a + b;
 }
'''
    after = {'Source.java': 'class Source {}',
             'Receiver.java': before['Receiver.java'][:-1] + moved + '}'}
    result = resolve(before, after)
    assert result.status == 'mapped' and result.declaration.name == 'moved', result
    # Identical inserted copies must still be rejected.
    duplicate = dict(after)
    duplicate['Receiver.java'] = after['Receiver.java'][:-1] + moved.replace('moved(', 'copy(') + '}'
    result = resolve(before, duplicate)
    assert result.status == 'unresolved', result
    # Global matching chooses one declaration even when a second file contains
    # an identical inserted successor; that must remain ambiguous.
    cross_file_copy = dict(after)
    cross_file_copy['Copy.java'] = 'class Copy {\n' + moved + '}'
    result = resolve(before, cross_file_copy)
    assert result.status == 'unresolved' and result.reason == 'duplicate_successor', result
    # Real implementation splitting across files must not be hidden by the forest.
    split = {
        'Source.java': '''class Source {
 int first(int x) {
  int a = x + 10;
  return a + Receiver.second(x);
 }
}''',
        'Receiver.java': before['Receiver.java'][:-1] + '''
 static int second(int x) {
  int b = x * 30;
  return b;
 }
}''',
    }
    result = resolve(before, split)
    assert result.status == 'unresolved' and result.reason == 'split_successor', result
    print('PASS: paired Java move, same/cross-file duplicate rejection, cross-file split rejection')


if __name__ == '__main__':
    main()
