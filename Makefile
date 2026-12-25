export PATH := /config/.local/bin:$(PATH)

CARD_SRC := custom_components/kmd_easy_energy/frontend/kmd-easy-energy-card.js
CARD_DIST := dist/kmd-easy-energy-card.js

.PHONY: check test js-check parity-check

check: js-check parity-check test

js-check:
	node --check $(CARD_DIST)

parity-check:
	cmp -s $(CARD_SRC) $(CARD_DIST)

test:
	ha-pytest -q
