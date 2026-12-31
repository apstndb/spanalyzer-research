export GOWORK := off
PYTHON ?= python3
OKF := go -C tools tool okf-check --repo-root .. --repository spanalyzer-research
REQUIREMENTS := knowledge/research/runtime-verification/evidence/fk-name-analysis-20261113/requirements.txt

.PHONY: check publication refresh source-check fk-check links
check:
	go -C tools mod tidy -diff
	go -C tools mod verify
	$(OKF) --gate all
	go -C tools tool markdown-language-check --repo-root ..
	$(PYTHON) -B tools/verify.py
	$(PYTHON) -B tools/test_verify.py
	$(PYTHON) -B tools/test_grok_trials.py
	$(PYTHON) -B tools/test_trial_workflow.py
	$(PYTHON) -B tools/test_result_oracle.py
	$(PYTHON) -B tools/test_reference_replay.py
	$(PYTHON) -B tools/check_reverification.py
	$(PYTHON) -B tools/replay.py

links:
	$(PYTHON) -B tools/test_check_links.py
	$(PYTHON) -B tools/check_links.py

publication:
	$(PYTHON) -B tools/manifest.py

refresh:
	$(PYTHON) -B tools/refresh.py

source-check:
	@test -n "$$SPANALYZER_SOURCE" || { echo "Set SPANALYZER_SOURCE to a full spanalyzer clone"; exit 1; }
	$(PYTHON) -B tools/verify.py --source "$$SPANALYZER_SOURCE"
	$(PYTHON) -B tools/replay.py history

fk-check:
	uv run --no-project --python 3.13 --with-requirements $(REQUIREMENTS) python -B tools/replay.py fk
