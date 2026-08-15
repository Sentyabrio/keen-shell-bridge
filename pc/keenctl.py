#!/usr/bin/env python3
"""PC client for keen-shell-bridge on Keenetic."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

DEFAULT_URL = os.environ.get("KEEN_BRIDGE_URL", "http://192.168.1.1:8787")


class Client:
    def __init__(self, base: str, timeout: float = 30.0) -> None:
        self.base = base.rstrip("/")
        self.timeout = timeout

    def request(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                payload = {"error": raw or str(e)}
            raise SystemExit(f"HTTP {e.code}: {payload}") from None
        except urllib.error.URLError as e:
            raise SystemExit(f"connect failed: {e.reason} ({self.base})") from None

    def health(self) -> Any:
        return self.request("GET", "/health")

    def exec(self, cmd: str, mode: str) -> Any:
        return self.request("POST", "/exec", {"cmd": cmd, "mode": mode})

    def job(self, job_id: str) -> Any:
        path = "/jobs/last" if job_id == "last" else f"/jobs/{job_id}"
        return self.request("GET", path)

    def output(self, job_id: str, offset: int) -> Any:
        if job_id == "last":
            job_id = self.job("last")["job_id"]
        return self.request("GET", f"/jobs/{job_id}/output?offset={offset}")

    def kill(self, job_id: str) -> Any:
        if job_id == "last":
            job_id = self.job("last")["job_id"]
        return self.request("POST", f"/jobs/{job_id}/kill")

    def session_reset(self) -> Any:
        return self.request("POST", "/session/reset")

    def shutdown(self) -> Any:
        return self.request("POST", "/shutdown")


TERMINAL = frozenset({"exited", "killed", "error"})


def _print_chunk(text: str) -> None:
    try:
        sys.stdout.write(text)
        sys.stdout.flush()
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "utf-8"
        sys.stdout.buffer.write(text.encode(enc, errors="replace"))
        sys.stdout.buffer.flush()


def cmd_health(c: Client, _args: argparse.Namespace) -> int:
    print(json.dumps(c.health(), ensure_ascii=False, indent=2))
    return 0


def cmd_exec(c: Client, args: argparse.Namespace) -> int:
    mode = "session" if args.session else "oneshot"
    resp = c.exec(args.cmd, mode)
    job_id = resp["job_id"]
    if not args.wait and not args.follow:
        print(job_id)
        return 0
    return _wait_tail(c, job_id, follow=args.follow, wait=True)


def cmd_status(c: Client, args: argparse.Namespace) -> int:
    print(json.dumps(c.job(args.job_id), ensure_ascii=False, indent=2))
    return 0


def cmd_tail(c: Client, args: argparse.Namespace) -> int:
    return _wait_tail(c, args.job_id, follow=args.follow, wait=args.wait)


def _wait_tail(c: Client, job_id: str, follow: bool, wait: bool) -> int:
    if job_id == "last":
        job_id = c.job("last")["job_id"]
    offset = 0
    exit_code = 0
    try:
        while True:
            chunk = c.output(job_id, offset)
            data = chunk.get("data") or ""
            if data:
                _print_chunk(data)
            offset = int(chunk.get("offset") or offset)
            state = chunk.get("state")
            if state in TERMINAL:
                meta = c.job(job_id)
                if meta.get("exit_code") is not None:
                    exit_code = int(meta["exit_code"])
                if meta.get("state") == "error" and meta.get("error"):
                    sys.stderr.write(f"error: {meta['error']}\n")
                if not follow:
                    break
                time.sleep(0.2)
                chunk2 = c.output(job_id, offset)
                if chunk2.get("data"):
                    _print_chunk(chunk2["data"])
                break
            if not wait and not follow:
                break
            time.sleep(0.25)
    except KeyboardInterrupt:
        sys.stderr.write("\n^C — killing remote job %s\n" % job_id)
        try:
            c.kill(job_id)
        except SystemExit as e:
            sys.stderr.write(str(e) + "\n")
        return 130
    return 0 if exit_code == 0 else (exit_code if 0 < exit_code < 256 else 1)


def cmd_kill(c: Client, args: argparse.Namespace) -> int:
    print(json.dumps(c.kill(args.job_id), ensure_ascii=False, indent=2))
    return 0


def cmd_session_reset(c: Client, _args: argparse.Namespace) -> int:
    print(json.dumps(c.session_reset(), ensure_ascii=False, indent=2))
    return 0


def cmd_shutdown(c: Client, _args: argparse.Namespace) -> int:
    print(json.dumps(c.shutdown(), ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="keenctl", description="Client for keen-shell-bridge")
    p.add_argument("--url", default=DEFAULT_URL, help=f"bridge URL (default {DEFAULT_URL})")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("health", help="check bridge")
    s.set_defaults(func=cmd_health)

    s = sub.add_parser("exec", help="run command")
    s.add_argument("cmd", help="shell command")
    s.add_argument("--session", action="store_true", help="use persistent session shell")
    s.add_argument("--wait", action="store_true", help="wait until finished and print output")
    s.add_argument("--follow", "-f", action="store_true", help="stream output until finished")
    s.set_defaults(func=cmd_exec)

    s = sub.add_parser("status", help="job status")
    s.add_argument("job_id", nargs="?", default="last")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("tail", help="read job output")
    s.add_argument("job_id", nargs="?", default="last")
    s.add_argument("--follow", "-f", action="store_true")
    s.add_argument("--wait", action="store_true", help="wait for completion")
    s.set_defaults(func=cmd_tail)

    s = sub.add_parser("kill", help="kill job")
    s.add_argument("job_id", nargs="?", default="last")
    s.set_defaults(func=cmd_kill)

    s = sub.add_parser("session-reset", help="reset session shell")
    s.set_defaults(func=cmd_session_reset)

    s = sub.add_parser("shutdown", help="stop bridge service via API")
    s.set_defaults(func=cmd_shutdown)

    return p


def main(argv: Optional[list] = None) -> int:
    # Python 3.6 compat: required=True on subparsers may fail — handle manually.
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except TypeError:
        # rebuild without required for ancient argparse
        return 2
    client = Client(args.url)
    return int(args.func(client, args))


if __name__ == "__main__":
    sys.exit(main())
