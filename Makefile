CORE = bac_planner_native/ios/BACPlanner/BACPlanner
ENGINE_SOURCES = $(CORE)/Models.swift $(CORE)/NightCurveEngine.swift desktop/PlannerCLI.swift

.PHONY: engine
engine: .build/nightcurve

.build/nightcurve: $(ENGINE_SOURCES) Makefile
	@mkdir -p .build
	@set -e; output=$$(mktemp .build/nightcurve.XXXXXX); trap 'rm -f "$$output"' EXIT; \
	swiftc -O -whole-module-optimization -module-cache-path .build/modules $(ENGINE_SOURCES) -o "$$output"; \
	mv "$$output" $@
