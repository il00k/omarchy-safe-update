.PHONY: test lint check

test:
	python3 -m unittest discover -s tests -v

lint:
	shellcheck -x install.sh uninstall.sh bin/omarchy-safe-update helpers/omarchy-safe-update-download
	python3 -m py_compile lib/osu/*.py
	python3 -m unittest tests.test_qml

check: lint test
