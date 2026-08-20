# m68k-test top-level Makefile
#
# The m68k-sail submodule is the oracle: `make model` builds its embeddable
# C model, and `make harness` links that into this repository's single-step
# driver.  Nothing here patches the model, and nothing here is Sail.
#
# Ground rule for every target below: **a target must never succeed silently
# after doing nothing.**  A target with nothing to do says exactly what is
# missing and exits non-zero, rather than letting empty work report green.
#
#   make help        list the targets and what each one needs

SUBMODULE   := m68k-sail
MODEL       := $(SUBMODULE)/build/m68k_model.c
HARNESS_DIR := harness
HARNESS     := $(HARNESS_DIR)/m68k-harness
RUNNER_DIR  := runners/reference
RUNNER_BIN  ?= $(RUNNER_DIR)/m68k-runner
SMOKE_DIR   := vectors/smoke
GENERATOR   ?= generator/generate.py

PYTHON      ?= python3
SCRIPTS     := .github/scripts

# What `make generate` runs.  TIER/OUT are what CI's model-bump job varies
# (it regenerates into a scratch tree and diffs).
TIER        ?= smoke
OUT         ?= $(SMOKE_DIR)
# Vectors per instruction.  A tier is 117-292 instructions per family member
# and there are five members, so CI wants a smaller number than a release run.
COUNT       ?= 4
GENERATE_CMD ?= $(PYTHON) $(GENERATOR) --all-machines --tier $(TIER) \
                --out $(OUT) --seed $(SEED) --count $(COUNT)

# Replay knobs (spec/RUNNING.md: a runner SHOULD randomize unlisted state and
# MUST log its seed).  SEED=0 means "fixed, reproducible"; `make selfcheck`
# picks a fresh random one and prints it.
SEED        ?= 0
REPLAYS     ?= 4
SELFCHECK_REPLAYS ?= 16
RUNNER_FLAGS ?= --harness $(HARNESS) --seed $(SEED) --replays $(REPLAYS)

.PHONY: all help model harness runner generate encodings test dryrun replay \
        selfcheck lint validate-schema compile-python check-size check-pin \
        check-provenance check-tier smoke-nonempty unittest clean

all: harness runner

help:
	@echo "m68k-test targets"
	@echo "  model             build the submodule's embeddable C model (needs sail)"
	@echo "  harness           build the single-step harness (needs the model)"
	@echo "  runner            build the reference runner (needs zlib only)"
	@echo "  test              round-trip: replay $(SMOKE_DIR) through runner+harness"
	@echo "  replay            the same tier through the second, Python replayer"
	@echo "  dryrun            model-free: vectors + runner only, no harness needed"
	@echo "  selfcheck         test again with a fresh random seed and more replays"
	@echo "  generate          regenerate a tier"
	@echo "  encodings         rebuild the encoding catalogue from the model"
	@echo "  unittest          the generator's unit tests"
	@echo "  lint              schema validation + python byte-compile + size gate"
	@echo "  check-pin         submodule clean and matching the recorded pointer"
	@echo "  check-provenance  vector provenance model.commit == submodule pointer"
	@echo "  check-tier        no files left behind by an interrupted run"

# --- Oracle -----------------------------------------------------------------

model:
	@git submodule update --init $(SUBMODULE)
	$(MAKE) -C $(SUBMODULE) model
	@test -f $(MODEL) || { \
		echo "ERROR: $(SUBMODULE) built but $(MODEL) is missing."; \
		echo "  The harness links that file; if its name changes upstream,"; \
		echo "  update MODEL here and harness/Makefile together."; exit 1; }

$(MODEL):
	@$(MAKE) model

harness: $(MODEL)
	$(MAKE) -C $(HARNESS_DIR)
	@test -x $(HARNESS) || { \
		echo "ERROR: $(HARNESS_DIR) built but $(HARNESS) is missing."; \
		echo "  docs/DECISIONS.md §4 fixes this path; update it there and"; \
		echo "  here together if it must change."; exit 1; }

# Fail if the submodule is dirty or ahead of the recorded pointer.
check-pin:
	@test -z "$$(git -C $(SUBMODULE) status --porcelain --ignored=no)" || \
		{ echo "ERROR: submodule $(SUBMODULE) has uncommitted changes"; exit 1; }
	@pin=$$(git ls-tree HEAD $(SUBMODULE) | awk '{print $$3}'); \
	 if [ -z "$$pin" ]; then \
		echo "ERROR: HEAD records no pointer for the $(SUBMODULE) submodule."; \
		echo "  Nothing can state which oracle produced which vectors until it"; \
		echo "  does. Commit the submodule and .gitmodules, then re-run."; \
		exit 1; \
	 fi; \
	 test "$$(git -C $(SUBMODULE) rev-parse HEAD)" = "$$pin" || \
		{ echo "ERROR: submodule $(SUBMODULE) checkout differs from the recorded pointer"; exit 1; }; \
	 echo "submodule pin OK: $$pin"

check-provenance:
	@$(PYTHON) $(SCRIPTS)/check-provenance.py

# --- Runner -----------------------------------------------------------------

runner:
	$(MAKE) -C $(RUNNER_DIR)
	@test -x $(RUNNER_BIN) || { \
		echo "ERROR: $(RUNNER_DIR) built but $(RUNNER_BIN) is missing."; \
		echo "  Set RUNNER_BIN=<path> to the runner's actual binary name."; \
		exit 1; }

# --- Generation -------------------------------------------------------------

generate: harness
	@test -f $(GENERATOR) || { \
		echo "ERROR: generator entry point $(GENERATOR) is missing"; exit 1; }
	$(GENERATE_CMD)

encodings: harness
	$(PYTHON) generator/encodings/extract.py --all

# --- Test -------------------------------------------------------------------

# Refuse to "pass" on an empty tier: replaying zero vectors is not a 100% pass
# rate, it is no test at all.
smoke-nonempty:
	@n=$$(find $(SMOKE_DIR) -type f \( -name '*.json' -o -name '*.json.gz' \) 2>/dev/null | wc -l); \
	 if [ "$$n" -eq 0 ]; then \
		echo "ERROR: $(SMOKE_DIR) contains no vector files."; \
		echo "  Reporting success on zero vectors would be a lie, so this fails."; \
		exit 1; \
	 fi; \
	 echo "smoke tier: $$n vector file(s)"

MODEL_SRCS  := $(wildcard $(SUBMODULE)/model/*.sail)
HARNESS_SRCS := $(wildcard $(HARNESS_DIR)/src/*.c $(HARNESS_DIR)/include/*.h)
RUNNER_SRCS := $(wildcard $(RUNNER_DIR)/src/*.c $(RUNNER_DIR)/src/*.h \
                          $(RUNNER_DIR)/include/*.h)

$(HARNESS): $(MODEL) $(HARNESS_SRCS)
	@$(MAKE) harness

$(RUNNER_BIN): $(RUNNER_SRCS)
	@$(MAKE) runner

test: smoke-nonempty $(HARNESS) $(RUNNER_BIN)
	$(RUNNER_BIN) $(RUNNER_FLAGS) $(SMOKE_DIR)

# The second, independent replayer.  A format misunderstanding has to occur
# twice, in two languages, to escape both.
replay: smoke-nonempty $(HARNESS)
	$(PYTHON) generator/replay.py --seed $(SEED) --replays 2 $(SMOKE_DIR)

# A model-free check: the runner's dry-run backend applies each vector's own
# `final` state, so this exercises the loader, the randomization envelope and
# the whole comparison engine against the real tier.
#
# It is NOT the round-trip check and must never be described as one: with the
# vector as its own oracle it cannot catch model drift, harness drift or a
# wrong expected output.  It catches malformed vectors and runner regressions.
#
# The negative control is the point of the second half: a comparison engine
# that reported nothing would make the first half pass vacuously.
dryrun: smoke-nonempty $(RUNNER_BIN)
	sh $(RUNNER_DIR)/tests/run_e2e.sh $(SMOKE_DIR)

# The same replay with a *fresh* random seed and more replays per vector, so
# that unlisted-state dependencies the generator missed show up.  The seed is
# printed first: a failure here is only useful if it can be reproduced.
selfcheck: SEED := $(shell od -An -N4 -tu4 /dev/urandom | tr -d ' ')
selfcheck: REPLAYS := $(SELFCHECK_REPLAYS)
selfcheck: smoke-nonempty $(HARNESS) $(RUNNER_BIN)
	@echo "self-fuzz spot-check: SEED=$(SEED) REPLAYS=$(REPLAYS)"
	@echo "reproduce with: make test SEED=$(SEED) REPLAYS=$(REPLAYS)"
	$(RUNNER_BIN) $(RUNNER_FLAGS) $(SMOKE_DIR)

# Two invocations because `.github` cannot be a Python package — a
# leading dot is not a legal identifier — so its tests need their own
# top-level directory.
unittest:
	$(PYTHON) -m unittest discover -s generator -t . -p 'test_*.py' -v
	$(PYTHON) -m unittest discover -s $(SCRIPTS)/tests -t $(SCRIPTS) \
		-p 'test_*.py' -v

# --- Lint: fast checks, no Sail toolchain, no built model -------------------

lint: validate-schema check-tier compile-python check-size

# Two complementary checks: the schema-level one (is the schema itself valid,
# and do the files satisfy it?) and the spec's own structural validator (the
# FORMAT.md rules JSON Schema cannot express).  The latter's --selftest proves
# it still rejects the deliberately bad examples, so a validator that has
# stopped validating is caught too.
validate-schema:
	@$(PYTHON) $(SCRIPTS)/validate-schema.py
	@echo "running spec/validate.py --selftest (good and deliberately-bad examples)"
	@$(PYTHON) spec/validate.py --selftest
	@n=$$(find vectors -type f \( -name '*.json' -o -name '*.json.gz' \) 2>/dev/null | wc -l); \
	 if [ "$$n" -gt 0 ]; then \
		echo "running spec/validate.py over $$n vector file(s)"; \
		$(PYTHON) spec/validate.py vectors || exit 1; \
	 else \
		echo "ERROR: no vector files to validate"; exit 1; \
	 fi

compile-python:
	@files=$$(find generator spec $(SCRIPTS) -name '*.py' 2>/dev/null | wc -l); \
	 echo "byte-compiling $$files python file(s)"; \
	 if [ "$$files" -eq 0 ]; then \
		echo "ERROR: no python sources found"; exit 1; \
	 else \
		PYTHONPYCACHEPREFIX=$${TMPDIR:-/tmp}/m68k-test-pycache \
		$(PYTHON) -m compileall -q generator spec $(SCRIPTS) || exit 1; \
	 fi

# Catch files an interrupted generation left behind: a stale vector is
# indistinguishable from a fresh one by schema, by validator and by
# provenance shape, so something has to look at what the run should have
# produced.
check-tier:
	@$(PYTHON) $(SCRIPTS)/check-tier-complete.py

check-size:
	@$(PYTHON) $(SCRIPTS)/check-large-files.py

clean:
	-$(MAKE) -C $(SUBMODULE) clean
	-$(MAKE) -C $(HARNESS_DIR) clean
	-$(MAKE) -C $(RUNNER_DIR) clean
	-find . -name '__pycache__' -type d -prune -exec rm -rf {} +
