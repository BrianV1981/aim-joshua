PYTHON ?= $(shell if [ -x ./joshua_os/venv/bin/python3 ]; then echo ./joshua_os/venv/bin/python3; else command -v python3 || command -v python; fi)

.PHONY: bench bench-locomo bench-code bench-offline test lint

bench: bench-code bench-locomo

bench-locomo:
	$(PYTHON) benchmarks/locomo/fetch_dataset.py
	$(PYTHON) benchmarks/locomo/run_benchmark.py --out benchmarks/locomo/results/locomo_ir_results.json

bench-code:
	$(PYTHON) benchmarks/code_retrieval/run_code_bench.py --out benchmarks/code_retrieval/results/code_retrieval_results.json

bench-offline:
	$(PYTHON) benchmarks/code_retrieval/run_code_bench.py --lexical-only

test:
	$(PYTHON) -m pytest tests/ -W error::DeprecationWarning

lint:
	$(PYTHON) -m ruff check --select F821,E722 joshua_os tests benchmarks
