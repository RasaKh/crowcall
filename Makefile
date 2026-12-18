.PHONY: all build submodules clean test

PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)

all: build

submodules:
	git submodule update --init --recursive

build:
	@if [ ! -f vendor/modem/Makefile ]; then git submodule update --init --recursive; fi
	$(MAKE) -C vendor/modem encode decode CXX="g++ -march=native"
	$(MAKE) -C vendor/disorders CXX="g++ -march=native"

clean:
	$(MAKE) -C vendor/modem clean
	$(MAKE) -C vendor/disorders clean

test: build
	$(PYTHON) test_audit.py
	$(PYTHON) test_smoke.py
	$(PYTHON) test_data.py
	$(PYTHON) test_regressions.py
	$(PYTHON) test_handover.py
	$(PYTHON) test_transport.py
	$(PYTHON) test_integration.py
