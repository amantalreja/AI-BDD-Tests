.PHONY: env-create preflight run-kan13 run-evaluation

PYTHON := $(shell if [ -x .venv/bin/python ]; then echo .venv/bin/python; elif command -v python >/dev/null 2>&1; then echo python; else echo python3; fi)

env-create:
	conda env create -f environment.yml

preflight:
	$(PYTHON) scripts/preflight_check.py --allow-non-conda

run-kan13:
	./scripts/run_kan13.sh

run-evaluation:
	DEPLOY_MANIFEST_PATH=deploy_manifest.json ./scripts/evaluate_generated_vs_ground_truth.sh
