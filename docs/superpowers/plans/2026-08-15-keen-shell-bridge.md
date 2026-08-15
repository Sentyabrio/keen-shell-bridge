# Keen Shell Bridge Implementation Plan

> **For agentic workers:** implement task-by-task; steps use checkbox syntax.

**Goal:** Entware HTTP shell bridge service + PC CLI so an AI can run router commands without fragile Keenetic SSH/`exec sh` sessions.

**Architecture:** Python3 stdlib HTTP server on router with oneshot/session jobs, disk-backed logs, Entware init.d; thin PC `keenctl` client.

**Tech Stack:** Python 3 stdlib only (`http.server`, `subprocess`, `json`, `threading`); Entware init.d; BusyBox `/bin/sh`.

## Global Constraints

- No auth/TLS (LAN open by design).
- Default bind `0.0.0.0:8787`.
- Stdlib only on both sides.
- Session completion via `__KEEN_DONE_<id>:<code>__` markers (no PTY).

---

### Task 1: Router bridge server

**Files:**
- Create: `router/keen_shell_bridge.py`

- [ ] Implement job store, oneshot runner, session runner with markers
- [ ] Implement HTTP endpoints from spec
- [ ] Soft-truncate output logs at ~8 MiB

### Task 2: Entware service + install

**Files:**
- Create: `router/S99keen-shell-bridge`
- Create: `router/install.sh`

- [ ] init.d start/stop/status with PID file
- [ ] install.sh copies files under `/opt` and enables service

### Task 3: PC CLI

**Files:**
- Create: `pc/keenctl.py`

- [ ] health/exec/status/tail/kill/session-reset/shutdown
- [ ] `--wait` and `--follow` for agent-friendly use

### Task 4: README

**Files:**
- Create: `README.md`

- [ ] Install, start/stop, example agent workflow
