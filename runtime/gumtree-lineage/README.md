# GumTree declaration lineage adapter

This module pins GumTree `4.0.0-beta8` and exposes one repository-owned JSON
contract for Java, Python, C, and C++ declaration mappings. GumTree supplies
AST mappings only; smell detection and build/test verification remain in the
Python Guard runtime.

Build with:

```sh
mvn -q -f runtime/gumtree-lineage/pom.xml package
```

The shaded runtime artifact is
`runtime/gumtree-lineage/target/gumtree-lineage.jar`.

The Guard-side resolution order is deliberately small:

1. A unique frozen declaration identity in the original file wins.
2. Otherwise GumTree is run against the original file first.
3. Only when the original file has no mapping are the other explicit changed
   files considered.
4. A unique mapping is `mapped`, no mapping is `deleted`, and parse errors,
   splits, duplicate successors, or multiple mappings are `unresolved`.

This contract is used by declaration-based Java guards (Long Method, Long
Parameter List, Feature Envy, Nested Complexity, Switch Statements, and
method-contained Mysterious Name) and by the corresponding Python/C/C++
function guards. Entity types that are not function declarations, such as
clone pairs, parameter groups, and whole-class profiles, retain their dedicated
Guard identities rather than being forced through a method mapper.
