PYTHON ?= uv run --locked python
TESTS ?= test_fidelity_generator test_fidelity_generated_replay test_fidelity_visibility

.PHONY: check smoke test observers
check:
	$(PYTHON) -B -m unittest -q $(TESTS)

smoke:
	$(PYTHON) -B -m tools.dev_smoke

test:
	$(PYTHON) -B -m unittest discover -q

observers:
	$(PYTHON) -B -m unittest discover -s tools -p 'test_*.py' -q
