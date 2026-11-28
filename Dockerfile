FROM swift:6.2-noble AS engine
WORKDIR /src
COPY desktop/PlannerCLI.swift ./
COPY bac_planner_native/ios/BACPlanner/BACPlanner/Models.swift bac_planner_native/ios/BACPlanner/BACPlanner/NightCurveEngine.swift ./
RUN swiftc -O -whole-module-optimization Models.swift NightCurveEngine.swift PlannerCLI.swift -o nightcurve

FROM swift:6.2-noble-slim
RUN apt-get update && apt-get install -y --no-install-recommends python3-venv && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt gunicorn
COPY --from=engine /src/nightcurve /usr/local/bin/nightcurve
COPY *.py ./
COPY stage4 ./stage4
ENV NIGHTCURVE_ENGINE=/usr/local/bin/nightcurve BAC_SCHEDULER_DB=/data/bac_scheduler.sqlite3 PORT=8000
VOLUME ["/data"]
CMD ["sh", "-ec", ": \"${BAC_SCHEDULER_SECRET:?Set a private session signing key}\"; exec /opt/venv/bin/gunicorn stage4.app:app --bind 0.0.0.0:${PORT} --workers 1 --timeout 240"]
