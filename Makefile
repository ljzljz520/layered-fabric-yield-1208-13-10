.PHONY: build verify test assistant-review bench all clean

PYTHON ?= python3

build:
	./scripts/build_native.sh

verify: build
	$(PYTHON) -m fabric_nesting.cli verify

test: build
	$(PYTHON) -m unittest discover -s tests -v

assistant-review: build
	$(PYTHON) -m fabric_nesting.cli assistant-review --threads 4

bench: build
	$(PYTHON) -m fabric_nesting.cli bench --runs 3

all: build verify test assistant-review bench

clean:
	rm -f build/libnls.so
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
