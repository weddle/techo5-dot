# SPDX-License-Identifier: MIT
# Deliberately separate from the installer and stock release builds.
export WORK ?= $(CURDIR)/build/work
export CACHE ?= $(CURDIR)/build/cache
export CROSS_COMPILE ?= arm-linux-gnueabihf-
export JOBS ?= 4

.PHONY: check fetch prepare build compile stage verify
check fetch prepare:
	python3 -B sources.py $@

# Fresh offline build. The individual steps can also be run separately.
build: prepare
	$(MAKE) compile
	$(MAKE) stage

compile:
	python3 -B sources.py prepared
	bash compile.sh

stage verify:
	python3 -B artifacts.py $@
