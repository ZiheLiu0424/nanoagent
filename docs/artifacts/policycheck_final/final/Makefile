# Run from the repository root with: make -C final <target>
# No target in this Makefile calls a model API or reads credentials.
SHELL := /bin/sh
.DEFAULT_GOAL := help

ifneq ($(shell basename "$$(pwd)"),final)
$(error Invoke this Makefile with make -C final from the project root)
endif

PYTHON ?= .venv/bin/python
UV ?= uv
PYTHON_PATH = $(if $(filter /%,$(PYTHON)),$(PYTHON),$(CURDIR)/$(PYTHON))
RUN = cd .. && "$(PYTHON_PATH)"

# Paths below are relative to the repository root, not the final directory.
# Fill these only with actual completed evidence collections.
PRIMARY_RUN ?=
SECONDARY_RUN ?=
SUPPLEMENTARY_RUN ?=
INCOMPLETE_PROBE ?=
TASK0_RUN ?= final/evidence/task0-app
ANALYSIS_DIR ?= final/report/analysis
METADATA ?= final/report/project.json
REPORT_PDF ?= final/report/Project_Final_Report.pdf

.PHONY: help install test lint analyze plot report

help:
	@printf '%s\n' \
	  'make -C final install     Install the separately pinned final environment (downloads packages).' \
	  'make -C final test        Run offline correctness, safety and analysis checks.' \
	  'make -C final lint        Check final Python sources without changing them.' \
	  'make -C final analyze PRIMARY_RUN=final/evidence/<complete-run> [SECONDARY_RUN=...]' \
	  'make -C final plot       Regenerate the main plots through the same audited analysis.' \
	  'make -C final report     Re-audit data, regenerate plots and build the English PDF.' \
	  'Use PYTHON=../.venv/bin/python to select the existing project interpreter.' \
	  'No target performs paid model calls or uploads a submission.'

install:
	"$(UV)" sync --frozen --python 3.12 --project .

test:
	$(RUN) -m pytest final/tests final/recovery/tests final/report/test_analysis.py -q

lint:
	$(RUN) -m ruff check final/experiment final/recovery/v3 final/recovery/tests final/recovery/audit_v3.py final/tools final/tests final/report/test_analysis.py

analyze:
	@test -n "$(PRIMARY_RUN)" || { printf '%s\n' 'Set PRIMARY_RUN to a complete real comparison collection; no placeholder results are generated.' >&2; exit 2; }
	$(RUN) final/tools/analyze_results.py \
	  --comparison-root "$(PRIMARY_RUN)" \
	  $(if $(SECONDARY_RUN),--comparison-root "$(SECONDARY_RUN)") \
	  $(if $(SUPPLEMENTARY_RUN),--supplementary-root "$(SUPPLEMENTARY_RUN)") \
	  $(if $(INCOMPLETE_PROBE),--incomplete-probe-root "$(INCOMPLETE_PROBE)") \
	  --task0-root "$(TASK0_RUN)" --output "$(ANALYSIS_DIR)"

# analyze_results.py is also the standalone main-plot generator. Re-auditing
# sources here avoids silently plotting an edited or stale analysis JSON file.
plot: analyze

report: plot
	$(RUN) final/tools/build_final_report.py \
	  --analysis "$(ANALYSIS_DIR)/analysis.json" --metadata "$(METADATA)" --output "$(REPORT_PDF)"
