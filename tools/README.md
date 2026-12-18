# tools

The test runner, the rule checker and the script that builds this site.

- `run_tests.py`: Runs every function's test cases in Python, TypeScript and Rust, against a scripted model or a real one.
- `check_rules.py`: Checks every code file against the coding rules, and runs the linters.
- `typecheck_ts.sh`: Type-checks the TypeScript files.
- `run_live.sh`: Starts a local model with llama.cpp and runs the real-model cases against it.
- `build_site.py`: Builds this site from the directories.
- `make_card.py`: Makes the share card, `assets/card.png`, from a screenshot of the built front page.
- `AUTHORING.md`: How a function is written, tested and documented here.
