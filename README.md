# AWS Strands BDD QA Orchestrator

This repo is focused on the KAN-13 AWS backend/worker QA flow. It pulls Jira requirements, inspects the KAN-13 target repo, generates pytest-bdd tests with Strands agents, runs cloud/local validation, and writes per-run stats under `run_stats/` and `run_history/`.

## Fresh Clone Setup

1. Clone the repo and enter it.

```bash
git clone <this-repo-url>
cd "AWS Strands and BDD testing"
```

2. Create the Python environment.

Conda:

```bash
conda env create -f environment.yml
conda activate aws-strands-bdd
python -m pip install -r requirements.txt
```

Or venv:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
```

3. Create local environment config.

```bash
cp .env.example .env
```

Fill in Jira and AWS/Bedrock values in `.env`. Do not commit `.env`.

Required Jira values:

```bash
JIRA_SERVER_URL=https://your-domain.atlassian.net
JIRA_EMAIL=you@example.com
JIRA_API_KEY=...
JIRA_PROJECT_KEY=KAN
```

Default model path is Bedrock:

```bash
LLM_PROVIDER=bedrock
AWS_REGION=us-east-1
BEDROCK_MODEL_ID=amazon.nova-pro-v1:0
```

4. Verify the environment.

```bash
python scripts/preflight_check.py --allow-non-conda
```

Expected result: `Preflight PASSED`.

## Deploy Manifest

The orchestrator needs a deploy manifest that describes the deployed AWS stack. A real `deploy_manifest.json` is local-only and ignored by git.

Generate one from CloudFormation:

```bash
python scripts/generate_deploy_manifest.py \
  --stack-name FannieAwsProjectStack \
  --out deploy_manifest.json
```

Or copy the template and fill values manually:

```bash
cp deploy_manifest.example.json deploy_manifest.json
```

## Main Commands

Run the full KAN-13 orchestrator against an existing manifest:

```bash
python main_orchestrator.py \
  --issue-id KAN-13 \
  --target-repo-url https://github.com/amantalreja/fannie-aws-project \
  --target-ref main \
  --deploy-manifest deploy_manifest.json
```

Generate the manifest and run KAN-13 in one command:

```bash
./scripts/run_kan13.sh
```

Run generated BDD only:

```bash
DEPLOY_MANIFEST_PATH=deploy_manifest.json ./scripts/run_generated_bdd.sh
```

Run generated local code/infra coverage only:

```bash
./scripts/run_generated_code_coverage.sh
```

Run generated BDD fixture replay against available oracle fixtures:

```bash
DEPLOY_MANIFEST_PATH=deploy_manifest.json ./scripts/run_ground_truth_bdd.sh
```

Run trusted Ground Truth suite:

```bash
./scripts/run_ground_truth.sh
```

Run the full generated-vs-ground-truth evaluation:

```bash
DEPLOY_MANIFEST_PATH=deploy_manifest.json ./scripts/evaluate_generated_vs_ground_truth.sh
```

## What Gets Generated

These paths are runtime outputs and are intentionally ignored:

- `.cache/target_repos/`
- `run_stats/`
- `run_history/`
- `tests/generated_bdd/features/<issue>_feature.feature`
- `tests/generated_bdd/step_defs/test_<issue>.py`
- `tests/generated_code_coverage/test_<issue>_code_coverage.py`
- coverage files, pytest caches, logs, and local manifests

These files are intentionally kept:

- `tests/generated_bdd/features/.gitkeep`
- `tests/generated_bdd/step_defs/.gitkeep`
- `tests/generated_code_coverage/.gitkeep`
- `tests/generated_bdd/features/oracle_fixture_replay.feature`
- `tests/generated_bdd/step_defs/test_oracle_fixture_replay.py`

The oracle replay files are reusable harness code. The issue-specific generated files are recreated by the orchestrator.

## Run Output Locations

Each run writes artifacts like logs, junit XML, coverage JSON, summaries, and evaluation reports under:

```text
run_stats/<run-id>/
run_history/<run-id>/
```

Those folders are local evidence, not source. Keep a copy outside git if you need to share a specific run report.

## Troubleshooting

If Jira fetch fails with `Issue does not exist or you do not have permission`, check:

- `JIRA_SERVER_URL`
- `JIRA_EMAIL`
- `JIRA_API_KEY`
- `JIRA_PROJECT_KEY`
- whether your account can view the issue in the browser

If Bedrock fails, check:

- AWS credentials are active
- `AWS_REGION`/`BEDROCK_REGION`
- Bedrock model access for `BEDROCK_MODEL_ID`

If generated tests are missing, rerun without `SKIP_GENERATION=1`.
