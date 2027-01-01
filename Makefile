PYTEST ?= $(shell command -v ha-pytest 2>/dev/null || echo pytest)

CARD_SRC := custom_components/kmd_easy_energy/frontend/kmd-easy-energy-card.js
CARD_DIST := dist/kmd-easy-energy-card.js

.PHONY: check test js-check js-test parity-check

check: js-check parity-check js-test test

js-check:
	node --check $(CARD_DIST)

parity-check:
	cmp -s $(CARD_SRC) $(CARD_DIST)

js-test:
	node --test tests/js/*.test.js

test:
	TZ=UTC $(PYTEST) -q
