SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
PYTHON ?= python3
export PYTHONDONTWRITEBYTECODE := 1
unexport PLE110_STOCK PLE110_REFERENCE PLE110_TEST_WORK

.PHONY: test bootloader android recovery kernel hardware verify

test: bootloader android recovery kernel hardware verify

bootloader:
	$(PYTHON) -IB bootloader/test_diagnose.py
	$(PYTHON) -IB bootloader/test_return.py
	$(PYTHON) -IB bootloader/test_c58.py
	$(PYTHON) -IB bootloader/test_console_lab.py
	$(PYTHON) -IB -m unittest discover -s bootloader/oemlock -p 'test_*.py'

android:
	bash -n android/select.sh
	$(PYTHON) -IB android/test_android.py

recovery:
	$(PYTHON) -IB recovery/test_recovery.py
	$(PYTHON) -IB recovery/test_inventory.py

kernel:
	for script in kernel/*.sh; do bash -n "$$script"; done
	$(PYTHON) -B kernel/test.py

hardware:
	cd hardware/boards && $(PYTHON) -B test_boards.py
	cd hardware/boards && $(PYTHON) -B boards.py identify --dtb-index 10 --dtbo-index 0
	cd hardware/boards && sha256sum --quiet -c SHA256SUMS
	cd hardware/audio && $(PYTHON) -B test_hardware.py
	cd hardware/audio && $(PYTHON) -B check.py --json | cmp - report.json
	cd hardware/audio && sha256sum --quiet -c SHA256SUMS

verify:
	$(PYTHON) -IB tools/verify.py
