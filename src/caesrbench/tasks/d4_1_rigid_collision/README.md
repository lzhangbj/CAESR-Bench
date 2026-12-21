# Retained infrastructure: d4_1_rigid_collision

This namespace supplies shared provider preflight, package receipts, state and runtime utilities.
It is not an additional active C2 task definition. Current tasks and delivery
roots are indexed in `doc/implementation/tasks/C2_CURRENT.json`. Existing module
paths are preserved because imports and source-bound receipts depend on them;
move them only with caller migration and renewed integrity checks.
