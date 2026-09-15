# C route

- Before editing, re-anchor the exact declaration and inspect its scope, linkage, prototypes/definitions, direct references, address-taking, macros, registrations, and platform-specific branches. Search provides candidates; confirm symbol identity before renaming.
- Choose the smallest complete symbol unit: one local declaration and its references, or one externally linked declaration/definition family when the source contract permits the rename.
- Rename the exact local, parameter, static function, field, or type selected by its declaration scope.
- Update direct references, prototypes/definitions, designated initializers, function-pointer uses, and related header declarations.
- Check macros, exported symbols, string/config registration, linker-visible names, and platform-specific branches before changing an externally meaningful name.
- Preserve established domain abbreviations and mathematical/iterator roles unless production context proves the name misleading.
- Rename one symbol family. Before calling `smell_verify`, search the old identifier in active code, headers, macros, registrations, and build-visible branches, inspect rather than blindly replace textual matches, then verify under the check policy below.

- Before the first edit, pin the selected symbol kind, name, containing function, and declaration line from the task. Rename that declaration and its bound references. After editing, re-read that exact scope; renaming a neighboring suspicious identifier does not repair this target.

Check policy: In a controller-managed, checkpoint-required `project_full` session, use `smell_verify` after a coherent edit; it returns source-only feedback until the Guard passes, then runs the configured build/tests. Do not invoke compilers or test runners manually there. Outside that protected session, run the nearest cheap compile or focused behavior check before `smell_verify`, following the frozen verification mode.
