# Contributing

Follow [AGENTS.md](AGENTS.md) and start with [project state](docs/PROJECT_STATE.md). Open one linked draft PR from validated `main`. Record local results and wait for required checks and applicable approval before merging.

For physical runs, record the RTL and tool revisions, constraints, seed, commands, budgets and artifact hashes. Preserve failed attempts. Compare PPA only under compatible inputs and units, and keep verification gates independent. [Evidence contract](docs/EVIDENCE_CONTRACT.md)

Put commands and findings in the matching guide. Use descriptive links and image alt text, and cite the receipt for each measured figure. Run `pytest -q tests/test_documentation.py` before opening a PR.
