.PHONY: env-create preflight run

env-create:
	conda env create -f environment.yml

preflight:
	python scripts/preflight_check.py

run:
	python scripts/preflight_check.py
	python main_orchestrator.py
