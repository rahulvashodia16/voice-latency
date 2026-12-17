PY = .venv/bin/python
WORKERS ?= 5

.PHONY: setup review live build test check calibrate loopback cold screen realtime freeze confirm phone sip-check sip-phone interrupt extensions export slides video
setup:
	bash scripts/setup.sh

review:
	$(PY) -m control.app

live:
	$(PY) -m control.app --paid

build:
	cd client && npm run build

test:
	$(PY) -m pytest -q -n $(WORKERS)

check: test calibrate loopback
	MEDIA_TEST=1 $(PY) -m pytest -q tests/test_phone.py tests/test_rooms.py tests/test_call_ui.py tests/test_review.py
	$(PY) -m bench.phone

cold:
	$(PY) -m bench.cold

calibrate:
	$(PY) -m bench.calibrate

loopback:
	$(PY) -m bench.loopback

screen:
	$(PY) -m bench.run screen --paid

realtime:
	$(PY) -m bench.run realtime_control --paid

freeze:
	$(PY) -m bench.freeze

confirm:
	$(PY) -m bench.run confirm --freeze runs/freeze.json --paid

phone:
	$(PY) -m bench.phone --paid

sip-check:
	SIP_TEST=1 $(PY) -m pytest -q tests/test_sip.py
	$(PY) -m bench.sip

sip-phone:
	$(PY) -m bench.sip --paid

interrupt:
	$(PY) -m bench.barge --paid

extensions:
	$(PY) -m bench.extension preempt --paid
	$(PY) -m bench.extension predict --paid
	$(PY) -m bench.extension endpoint --paid
	$(PY) -m bench.extension validation --paid

export:
	$(PY) -m bench.export
	$(PY) -m bench.standalone
	$(PY) -m bench.audit

slides:
	$(PY) -m presentation.deck

video:
	$(PY) -m presentation.video --paid
