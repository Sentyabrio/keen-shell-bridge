# Keen Shell Bridge — Design

**Date:** 2026-08-15  
**Status:** approved for implementation

## Problem

Keenetic SSH lands in NDMS CLI; Linux shell needs `exec sh`. Keeping an interactive SSH session for an AI agent is fragile. Need a LAN HTTP bridge that runs as a background service after one manual start.

## Goals

- Run as Entware init.d service (`start` / `stop` / `restart` / `status`); no need to keep SSH open.
- HTTP API on LAN for exec, status, output tail, kill.
- Know whether a command finished normally, was killed, or failed.
- Stream long / infinite output via offset polling.
- Hybrid modes: `oneshot` (default) and persistent `session`.
- Thin PC CLI (`keenctl`) for agents.

## Non-goals

- Auth / TLS (explicitly: LAN open, no token).
- WAN exposure.
- Full PTY / interactive TUI (vim, etc.).
- Replacing Keenetic NDMS CLI.

## Architecture

1. **`keen_shell_bridge.py`** on router (Python 3 / Entware) — HTTP server + job manager.
2. **`S99keen-shell-bridge`** — Entware init script, PID file, background process.
3. **`keenctl`** on PC — HTTP client wrappers.

Job state on disk under `/opt/var/keen-shell-bridge/jobs/<id>/`:
- `meta.json` — status fields
- `output.log` — combined stdout/stderr

Default listen: `0.0.0.0:8787`.

## API

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/health` | liveness |
| POST | `/exec` | start command |
| GET | `/jobs/{id}` | job status |
| GET | `/jobs/last` | last job |
| GET | `/jobs/{id}/output?offset=N` | log chunk + next offset |
| POST | `/jobs/{id}/kill` | kill job process |
| POST | `/session/reset` | recreate session shell |
| POST | `/shutdown` | stop service |

### POST `/exec` body

```json
{ "cmd": "ls -la /opt", "mode": "oneshot" }
```

`mode`: `oneshot` | `session` (default `oneshot`).

Response: `{ "job_id": "..." }`.

### Job states

`queued` → `running` → `exited` | `killed` | `error`

Meta fields: `job_id`, `mode`, `cmd`, `pid`, `state`, `exit_code`, `started_at`, `finished_at`, `error`.

### Output polling

`GET .../output?offset=0` returns `{ "offset": <new>, "data": "<text>", "state": "..." }`.  
Client loops until `state` is terminal and no more data (or uses `keenctl wait` / `tail`).

## Execution model

### Oneshot

`subprocess.Popen(["/bin/sh", "-c", cmd], stdout=logfile, stderr=STDOUT)`.  
Watcher sets `exit_code` and `state=exited` when process ends.

### Session

One long-lived `/bin/sh` (or `/opt/bin/bash` if present). Each session command:

1. Create job id and append marker protocol to shell stdin.
2. Shell runs command; bridge detects completion via unique end marker with exit code:
   `printf '\n__KEEN_DONE_<id>:%s__\n' "$?"`
3. Output between start and marker goes to that job's log (also appended to session log).

`cd` / `export` persist in the session process. `POST /session/reset` kills and respawns shell.

No real PTY — interactive full-screen programs unsupported.

## Service lifecycle

Entware: `/opt/etc/init.d/S99keen-shell-bridge`

- `start` — background python, write PID
- `stop` — SIGTERM then SIGKILL
- `restart`, `status`
- Enabled by default after install; user can disable autostart by renaming/removing init link pattern used by Entware (`ENABLED=yes/no` in script)

Install paths:
- `/opt/bin/keen_shell_bridge.py` (or `/opt/share/keen-shell-bridge/`)
- `/opt/etc/init.d/S99keen-shell-bridge`
- state: `/opt/var/keen-shell-bridge/`
- log: `/opt/var/log/keen-shell-bridge.log`

## PC client

`keenctl` (Python 3, stdlib only):

- `keenctl health`
- `keenctl exec [--session] [--wait] "cmd"`
- `keenctl status [job_id|last]`
- `keenctl tail [job_id|last] [--follow]`
- `keenctl kill [job_id|last]`
- `keenctl session-reset`
- `keenctl shutdown`

Env: `KEEN_BRIDGE_URL` default `http://192.168.1.1:8787`.

## Security

LAN-only intended. No authentication. Anyone on Wi‑Fi can execute commands as the service user (typically root on Entware). Do not port-forward to WAN. Stop service when not needed.

## Limits

- Output log size: soft rotate/truncate per job at ~8 MiB (keep tail).
- Concurrent oneshots: allowed; session commands serialized (one active session job at a time).
- Python 3 required on router via Entware.
