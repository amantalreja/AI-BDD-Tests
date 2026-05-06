# AWS Strands and BDD Testing

## Canonical Runtime (Conda)

This project is standardized on a dedicated Conda environment to prevent
interpreter drift and dependency mismatches (for example, `anthropic` import errors).

Environment name: `aws-strands-bdd`

## Setup

```bash
conda env create -f environment.yml
conda activate aws-strands-bdd
python -m pip install -r requirements.txt
```

## Verify Active Interpreter

Run these checks before starting the orchestrator:

```bash
which python
python -c "import anthropic; import strands; print('imports-ok')"
python scripts/preflight_check.py
```

Expected:
- `which python` points to your Conda environment path.
- Import check prints `imports-ok`.
- Preflight prints `Preflight PASSED`.

## Canonical Run Path

Use one command path only:

```bash
python main_orchestrator.py
```

Or run with preflight gate:

```bash
./scripts/run_orchestrator.sh
```

Note: the launcher prefers `python` and automatically falls back to `python3`
if `python` is unavailable in your shell.

## What Preflight Validates

- Active Conda environment is `aws-strands-bdd`.
- Required imports are available:
  - `anthropic`
  - `strands`
  - `jira`
  - `pytest_bdd`
- Required environment variables exist (loaded from `.env` if present):
  - `ANTHROPIC_API_KEY`
  - `JIRA_SERVER_URL`
  - `JIRA_EMAIL`
  - `JIRA_API_KEY`
  - `JIRA_PROJECT_KEY`

## Acceptance / Smoke Tests

### Fresh shell test
```bash
conda activate aws-strands-bdd
python scripts/preflight_check.py
python main_orchestrator.py
```
Expected: no `ModuleNotFoundError: anthropic`.

### Negative-path test
```bash
conda deactivate
python scripts/preflight_check.py
```
Expected: preflight fails with a clear "Conda environment is not active" message.

### Interpreter consistency test
```bash
which python
python -c "import anthropic; import strands"
```
Expected: Conda interpreter path + successful imports.
