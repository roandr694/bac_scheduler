# BAC Planner Backend

This backend is a deployable copy of the Python planner API used by the web
version and kept here as a reference implementation.

The native iPhone app in `../ios/BACPlanner` does not call this backend. It
runs its own Swift calculation engine fully on-device.

## Local Development

```bash
python -m pip install -r requirements.txt
python stage4/app.py
```

## Docker

```bash
docker build -t bac-planner-backend .
docker run --rm -p 8000:8000 \
  -e BAC_SCHEDULER_SECRET="replace-with-a-long-random-secret" \
  -e BAC_SCHEDULER_DB="/data/bac_scheduler.sqlite3" \
  -v "$PWD/data:/data" \
  bac-planner-backend
```

Production hosting must provide HTTPS and persistent storage mounted at
`/data` or another path configured by `BAC_SCHEDULER_DB`.
