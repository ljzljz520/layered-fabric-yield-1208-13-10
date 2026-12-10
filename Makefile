PYTHON ?= python3

.PHONY: build verify test bench all clean

build:
	./scripts/build_native.sh

verify: build
	$(PYTHON) -m fabric_nesting.cli verify

test: build
	$(PYTHON) -m unittest discover -s tests -v

bench: build
	$(PYTHON) -m fabric_nesting.cli bench --runs 3

all: build verify test bench

clean:
	rm -f build/libnls.so
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
