## Change

What changes for users or maintainers?

## Verification

Which checks passed? Identify any remaining hardware or platform checks.

## Documentation impact

If behavior, permissions, processes, model support or setup changed, update the affected guide and diagrams in this PR. Otherwise explain why the existing documentation still applies.

Run `python3 scripts/update_architecture.py --check`. If the runtime reference changed, regenerate it with `python3 scripts/update_architecture.py` and include the result. Run `python3 -m unittest discover -s tests -p test_documentation.py` to check links and diagram source paths.
