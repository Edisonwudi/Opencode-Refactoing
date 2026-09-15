# C route

- Before editing, trace the deepest branch/loop chain together with mutations, short-circuit conditions, error codes, `errno`, loop exits, labels, callbacks, and every cleanup obligation.
- Use the Guard's `current` and inclusive `passing_max` as the target. On every path tied at the current maximum, choose the first control node beyond the passing boundary as the cut point. Flatten that control or extract its complete subtree; changing one tied path or extracting only the deepest leaf usually leaves the maximum unchanged.
- Choose the smallest complete control-flow unit at that cut point that can be flattened or extracted without separating an effect from its guard; source inspection, not a generated list, establishes that boundary.
- Use guard exits only when they preserve all required cleanup; consolidate cleanup through existing labels rather than leaking resources.
- Extract one complete branch/loop with explicit state and error propagation. Preserve short-circuit order, mutations, `errno`, fallthrough, and partial effects.
- A state table or function-pointer dispatch is appropriate only when it makes the transition model explicit.
- Do not copy nested logic into macros or a helper while leaving the original path active.
- Transform the tied maximum-depth hotspots as one coherent edit. Before calling `smell_verify`, re-read all affected exits and cleanup labels and search for the original nested body or condition chain left active in macros or helpers. In a controller-managed `project_full` session, make that call once after the coherent edit; outside it, run the nearest cheap compile or focused behavior check first.
