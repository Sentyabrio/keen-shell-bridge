#!/opt/bin/python3
# Keen Shell Bridge — LAN HTTP API for oneshot/session shell jobs on Keenetic/Entware.
# Stdlib-light friendly: no uuid/pathlib/http.server/email.
# WARNING: no auth. Anyone on the LAN can execute commands. Do not expose to WAN.

import argparse
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time

DEFAULT_HOST = "lan"  # bind LAN IP only (never WAN). Use explicit IP or 127.0.0.1 if needed.
DEFAULT_PORT = 8787
MAX_LOG_BYTES = 8 * 1024 * 1024
DONE_RE = re.compile(rb"__KEEN_DONE_([0-9a-f]+):(-?\d+)__\n?")


def utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def new_job_id():
    return "%d%s" % (int(time.time() * 1000), os.urandom(8).hex())


def _ip_to_int(ip):
    parts = ip.split(".")
    if len(parts) != 4:
        raise ValueError(ip)
    n = 0
    for p in parts:
        x = int(p)
        if x < 0 or x > 255:
            raise ValueError(ip)
        n = (n << 8) | x
    return n


def is_private_ipv4(ip):
    """Loopback + RFC1918 + link-local. Not CGNAT/public — WAN clients rejected."""
    if not ip:
        return False
    if ip.startswith("127."):
        return True
    try:
        n = _ip_to_int(ip)
    except ValueError:
        return False
    if (n & 0xFF000000) == 0x0A000000:  # 10.0.0.0/8
        return True
    if (n & 0xFFF00000) == 0xAC100000:  # 172.16.0.0/12
        return True
    if (n & 0xFFFF0000) == 0xC0A80000:  # 192.168.0.0/16
        return True
    if (n & 0xFFFF0000) == 0xA9FE0000:  # 169.254.0.0/16
        return True
    return False


def _iface_ipv4(iface):
    try:
        out = subprocess.check_output(
            ["ip", "-4", "-o", "addr", "show", "dev", iface],
            stderr=subprocess.DEVNULL,
        ).decode("utf-8", "replace")
        # 2: br0    inet 192.168.1.1/24 ...
        m = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+)", out)
        if m and is_private_ipv4(m.group(1)):
            return m.group(1)
    except Exception:
        pass
    try:
        out = subprocess.check_output(
            ["ifconfig", iface],
            stderr=subprocess.DEVNULL,
        ).decode("utf-8", "replace")
        m = re.search(r"inet(?: addr:)?\s*(\d+\.\d+\.\d+\.\d+)", out)
        if m and is_private_ipv4(m.group(1)):
            return m.group(1)
    except Exception:
        pass
    return None


def detect_lan_ipv4():
    for iface in ("br0", "br1", "bridge0", "lan1", "eth0"):
        ip = _iface_ipv4(iface)
        if ip:
            return ip
    try:
        out = subprocess.check_output(
            ["ip", "-4", "-o", "addr", "show"],
            stderr=subprocess.DEVNULL,
        ).decode("utf-8", "replace")
        for m in re.finditer(r"\binet\s+(\d+\.\d+\.\d+\.\d+)", out):
            ip = m.group(1)
            if is_private_ipv4(ip) and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    return None


def resolve_bind_host(host):
    h = (host or "lan").strip().lower()
    if h in ("lan", "auto", "local"):
        ip = detect_lan_ipv4()
        if not ip:
            sys.stderr.write(
                "WARN: cannot detect LAN IP, binding 127.0.0.1 only "
                "(set --host 192.168.x.x explicitly)\n"
            )
            return "127.0.0.1"
        return ip
    if h in ("all", "any", "0.0.0.0"):
        # Still LAN-filtered at accept(); binding all ifaces is discouraged.
        sys.stderr.write(
            "WARN: binding 0.0.0.0 — non-private clients will still be dropped\n"
        )
        return "0.0.0.0"
    return host


def ensure_dir(path):
    if not os.path.isdir(path):
        os.makedirs(path)


def atomic_write_json(path, data):
    ensure_dir(os.path.dirname(path))
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2))
        f.write("\n")
    os.replace(tmp, path)


def read_json(path):
    with open(path, "r") as f:
        return json.load(f)


class JobStore(object):
    def __init__(self, root):
        self.root = root
        ensure_dir(root)
        ensure_dir(os.path.join(root, "jobs"))
        self._lock = threading.RLock()
        self._last_id = None
        self._procs = {}

    def job_dir(self, job_id):
        return os.path.join(self.root, "jobs", job_id)

    def meta_path(self, job_id):
        return os.path.join(self.job_dir(job_id), "meta.json")

    def log_path(self, job_id):
        return os.path.join(self.job_dir(job_id), "output.log")

    def create(self, cmd, mode):
        job_id = new_job_id()
        d = self.job_dir(job_id)
        ensure_dir(d)
        with open(self.log_path(job_id), "wb") as f:
            pass
        meta = {
            "job_id": job_id,
            "mode": mode,
            "cmd": cmd,
            "pid": None,
            "state": "queued",
            "exit_code": None,
            "started_at": None,
            "finished_at": None,
            "error": None,
        }
        atomic_write_json(self.meta_path(job_id), meta)
        with self._lock:
            self._last_id = job_id
        return job_id

    def update(self, job_id, **fields):
        with self._lock:
            meta = read_json(self.meta_path(job_id))
            meta.update(fields)
            atomic_write_json(self.meta_path(job_id), meta)
            return meta

    def get(self, job_id):
        path = self.meta_path(job_id)
        if not os.path.isfile(path):
            raise KeyError(job_id)
        return read_json(path)

    def last_id(self):
        with self._lock:
            if self._last_id and os.path.isfile(self.meta_path(self._last_id)):
                return self._last_id
            jobs_root = os.path.join(self.root, "jobs")
            names = []
            if os.path.isdir(jobs_root):
                for name in os.listdir(jobs_root):
                    p = os.path.join(jobs_root, name)
                    if os.path.isdir(p):
                        names.append((os.path.getmtime(p), name))
            names.sort(reverse=True)
            self._last_id = names[0][1] if names else None
            return self._last_id

    def register_proc(self, job_id, proc):
        with self._lock:
            self._procs[job_id] = proc

    def pop_proc(self, job_id):
        with self._lock:
            return self._procs.pop(job_id, None)

    def get_proc(self, job_id):
        with self._lock:
            return self._procs.get(job_id)

    def append_log(self, job_id, data):
        if not data:
            return
        path = self.log_path(job_id)
        with open(path, "ab") as f:
            f.write(data)
        self._maybe_trim(path)

    def _maybe_trim(self, path):
        try:
            size = os.path.getsize(path)
        except OSError:
            return
        if size <= MAX_LOG_BYTES:
            return
        keep = MAX_LOG_BYTES // 2
        with open(path, "rb") as f:
            f.seek(-keep, os.SEEK_END)
            tail = f.read()
        with open(path, "wb") as f:
            f.write(b"...[truncated]...\n")
            f.write(tail)

    def read_output(self, job_id, offset):
        meta = self.get(job_id)
        path = self.log_path(job_id)
        size = os.path.getsize(path) if os.path.isfile(path) else 0
        if offset < 0:
            offset = 0
        if offset > size:
            offset = size
        data = b""
        if offset < size:
            with open(path, "rb") as f:
                f.seek(offset)
                data = f.read()
        return {
            "job_id": job_id,
            "offset": offset + len(data),
            "data": data.decode("utf-8", "replace"),
            "state": meta.get("state"),
            "exit_code": meta.get("exit_code"),
        }


class SessionShell(object):
    def __init__(self, store, shell):
        self.store = store
        self.shell = shell
        self._lock = threading.RLock()
        self._proc = None
        self._active_job = None
        self._buf = bytearray()

    def ensure(self):
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return
            self._spawn()

    def reset(self):
        with self._lock:
            self._kill_unlocked()
            self._spawn()

    def _spawn(self):
        self._buf = bytearray()
        self._active_job = None
        self._proc = subprocess.Popen(
            [self.shell],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
            start_new_session=True,
        )
        t = threading.Thread(target=self._read_loop, name="session-reader")
        t.daemon = True
        t.start()

    def _kill_unlocked(self):
        if not self._proc:
            return
        try:
            os.killpg(self._proc.pid, signal.SIGTERM)
        except Exception:
            try:
                self._proc.terminate()
            except Exception:
                pass
        try:
            self._proc.wait(timeout=2)
        except Exception:
            try:
                os.killpg(self._proc.pid, signal.SIGKILL)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
        self._proc = None

    def _read_loop(self):
        proc = self._proc
        if not proc or not proc.stdout:
            return
        while True:
            chunk = proc.stdout.read(4096)
            if not chunk:
                break
            with self._lock:
                self._buf.extend(chunk)
                self._drain_unlocked()
        with self._lock:
            if self._active_job:
                self.store.update(
                    self._active_job,
                    state="error",
                    finished_at=utc_now(),
                    error="session shell closed while job running",
                )
                self._active_job = None

    def _drain_unlocked(self):
        while True:
            m = DONE_RE.search(self._buf)
            if not m:
                if self._active_job and self._buf:
                    safe = len(self._buf) - 64
                    if safe > 0:
                        out = bytes(self._buf[:safe])
                        del self._buf[:safe]
                        self.store.append_log(self._active_job, out)
                break
            before = bytes(self._buf[: m.start()])
            job_id = m.group(1).decode("ascii")
            code = int(m.group(2))
            del self._buf[: m.end()]
            if self._active_job == job_id:
                if before:
                    self.store.append_log(job_id, before)
                self.store.update(
                    job_id,
                    state="exited",
                    exit_code=code,
                    finished_at=utc_now(),
                )
                self.store.pop_proc(job_id)
                self._active_job = None
            elif before and self._active_job:
                self.store.append_log(self._active_job, before)

    def run(self, job_id, cmd):
        with self._lock:
            self.ensure()
            if self._active_job:
                self.store.update(
                    job_id,
                    state="error",
                    finished_at=utc_now(),
                    error="another session job is already running",
                )
                return
            self._active_job = job_id
            self.store.register_proc(job_id, self._proc)
            self.store.update(
                job_id,
                state="running",
                pid=self._proc.pid,
                started_at=utc_now(),
            )
            escaped = cmd.replace("'", "'\\''")
            payload = (
                "eval '%s'\n"
                "printf '\\n__KEEN_DONE_%s:%%s__\\n' \"$?\"\n"
            ) % (escaped, job_id)
            try:
                self._proc.stdin.write(payload.encode("utf-8", "replace"))
                self._proc.stdin.flush()
            except Exception as e:
                self.store.update(
                    job_id,
                    state="error",
                    finished_at=utc_now(),
                    error=str(e),
                )
                self._active_job = None
                self.store.pop_proc(job_id)


class Bridge(object):
    def __init__(self, state_dir, host, port, shell):
        self.state_dir = state_dir
        self.host = resolve_bind_host(host)
        self.port = port
        self.store = JobStore(state_dir)
        self.session = SessionShell(self.store, shell)
        self._shutdown = threading.Event()
        self._sock = None
        self._reject_log_ts = 0

    def start_oneshot(self, job_id, cmd):
        log_path = self.store.log_path(job_id)
        logf = open(log_path, "ab", buffering=0)
        try:
            proc = subprocess.Popen(
                [self.session.shell, "-c", cmd],
                stdout=logf,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception as e:
            logf.close()
            self.store.update(
                job_id,
                state="error",
                finished_at=utc_now(),
                error=str(e),
            )
            return

        self.store.register_proc(job_id, proc)
        self.store.update(job_id, state="running", pid=proc.pid, started_at=utc_now())

        def waiter():
            try:
                code = proc.wait()
            except Exception as e:
                self.store.update(job_id, state="error", finished_at=utc_now(), error=str(e))
                try:
                    logf.close()
                except Exception:
                    pass
                self.store.pop_proc(job_id)
                return
            meta = self.store.get(job_id)
            if meta.get("state") != "killed":
                self.store.update(
                    job_id,
                    state="exited",
                    exit_code=code,
                    finished_at=utc_now(),
                )
            self.store.pop_proc(job_id)
            try:
                logf.close()
            except Exception:
                pass

        t = threading.Thread(target=waiter, name="wait-%s" % job_id)
        t.daemon = True
        t.start()

    def exec_cmd(self, cmd, mode):
        if mode not in ("oneshot", "session"):
            mode = "oneshot"
        job_id = self.store.create(cmd, mode)
        if mode == "oneshot":
            self.start_oneshot(job_id, cmd)
        else:
            t = threading.Thread(target=self.session.run, args=(job_id, cmd), name="session-%s" % job_id)
            t.daemon = True
            t.start()
        return job_id

    def kill(self, job_id):
        meta = self.store.get(job_id)
        if meta.get("state") not in ("queued", "running"):
            return meta
        meta = self.store.update(
            job_id,
            state="killed",
            finished_at=utc_now(),
            exit_code=-9,
        )
        proc = self.store.get_proc(job_id)
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if meta.get("mode") == "session":
            try:
                self.session.reset()
            except Exception:
                pass
        return meta

    def handle(self, method, path, query, body):
        path = path.rstrip("/") or "/"

        if method == "GET" and path == "/health":
            return 200, {
                "ok": True,
                "time": utc_now(),
                "bind": "%s:%s" % (self.host, self.port),
                "lan_only": True,
            }

        if method == "GET" and path == "/jobs/last":
            jid = self.store.last_id()
            if not jid:
                return 404, {"error": "no jobs"}
            return 200, self.store.get(jid)

        m = re.match(r"^/jobs/([^/]+)$", path)
        if method == "GET" and m:
            jid = m.group(1)
            try:
                return 200, self.store.get(jid)
            except KeyError:
                return 404, {"error": "job not found"}

        m = re.match(r"^/jobs/([^/]+)/output$", path)
        if method == "GET" and m:
            jid = m.group(1)
            try:
                offset = int(query.get("offset", ["0"])[0])
            except ValueError:
                return 400, {"error": "bad offset"}
            try:
                return 200, self.store.read_output(jid, offset)
            except KeyError:
                return 404, {"error": "job not found"}

        if method == "POST" and path == "/exec":
            cmd = body.get("cmd")
            if not isinstance(cmd, str) or not cmd.strip():
                return 400, {"error": "cmd required"}
            mode = body.get("mode") or "oneshot"
            return 200, {"job_id": self.exec_cmd(cmd, str(mode))}

        if method == "POST" and path == "/session/reset":
            try:
                self.session.reset()
                return 200, {"ok": True}
            except Exception as e:
                return 500, {"error": str(e)}

        if method == "POST" and path == "/shutdown":
            t = threading.Thread(target=self.request_shutdown)
            t.daemon = True
            t.start()
            return 200, {"ok": True, "stopping": True}

        m = re.match(r"^/jobs/([^/]+)/kill$", path)
        if method == "POST" and m:
            jid = m.group(1)
            try:
                return 200, self.kill(jid)
            except KeyError:
                return 404, {"error": "job not found"}

        return 404, {"error": "not found"}

    def request_shutdown(self):
        time.sleep(0.15)
        self._shutdown.set()
        try:
            if self._sock:
                self._sock.close()
        except Exception:
            pass

    def serve_forever(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.listen(32)
        self._sock.settimeout(1.0)
        sys.stderr.write(
            "keen-shell-bridge listening on http://%s:%s (LAN clients only)\n"
            % (self.host, self.port)
        )
        while not self._shutdown.is_set():
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            peer = addr[0] if addr else ""
            if not is_private_ipv4(peer):
                now = time.time()
                if now - self._reject_log_ts > 30:
                    sys.stderr.write("reject non-LAN client %s\n" % peer)
                    self._reject_log_ts = now
                try:
                    conn.close()
                except Exception:
                    pass
                continue
            t = threading.Thread(target=self._serve_client, args=(conn, addr))
            t.daemon = True
            t.start()
        try:
            self._sock.close()
        except Exception:
            pass

    def _serve_client(self, conn, _addr):
        try:
            conn.settimeout(30)
            req = b""
            while b"\r\n\r\n" not in req and len(req) < 65536:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                req += chunk
            if not req:
                return
            header_blob, _, rest = req.partition(b"\r\n\r\n")
            lines = header_blob.decode("iso-8859-1", "replace").split("\r\n")
            parts = lines[0].split()
            if len(parts) < 2:
                return
            method, raw_path = parts[0].upper(), parts[1]
            headers = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            length = int(headers.get("content-length", "0") or 0)
            body_raw = rest
            while len(body_raw) < length:
                chunk = conn.recv(min(4096, length - len(body_raw)))
                if not chunk:
                    break
                body_raw += chunk
            path = raw_path
            query = {}
            if "?" in raw_path:
                path, qs = raw_path.split("?", 1)
                for pair in qs.split("&"):
                    if not pair:
                        continue
                    if "=" in pair:
                        k, v = pair.split("=", 1)
                    else:
                        k, v = pair, ""
                    query.setdefault(_urldecode(k), []).append(_urldecode(v))
            body = {}
            if body_raw:
                try:
                    body = json.loads(body_raw.decode("utf-8"))
                except Exception:
                    self._send(conn, 400, {"error": "invalid json"})
                    return
            code, obj = self.handle(method, path, query, body)
            self._send(conn, code, obj)
        except Exception as e:
            try:
                self._send(conn, 500, {"error": str(e)})
            except Exception:
                pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _send(self, conn, code, obj):
        payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        reason = {200: "OK", 400: "Bad Request", 404: "Not Found", 500: "Error"}.get(code, "OK")
        head = (
            "HTTP/1.1 %d %s\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            "Content-Length: %d\r\n"
            "Connection: close\r\n"
            "\r\n"
        ) % (code, reason, len(payload))
        conn.sendall(head.encode("ascii") + payload)


def _urldecode(s):
    # Minimal percent-decoder (stdlib urllib may pull heavy deps on some builds).
    out = []
    i = 0
    s = s.replace("+", " ")
    while i < len(s):
        if s[i] == "%" and i + 2 < len(s):
            try:
                out.append(chr(int(s[i + 1 : i + 3], 16)))
                i += 3
                continue
            except ValueError:
                pass
        out.append(s[i])
        i += 1
    return "".join(out)


def pick_shell():
    for candidate in ("/opt/bin/bash", "/bin/bash", "/bin/sh", "/opt/bin/sh"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return "/bin/sh"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Keen Shell Bridge")
    parser.add_argument(
        "--host",
        default=os.environ.get("KEEN_BRIDGE_HOST", DEFAULT_HOST),
        help="bind address: lan (default), 192.168.x.x, or 127.0.0.1",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("KEEN_BRIDGE_PORT", DEFAULT_PORT)),
        help="TCP port (default %s)" % DEFAULT_PORT,
    )
    parser.add_argument(
        "--state-dir",
        default=os.environ.get("KEEN_BRIDGE_STATE", "/opt/var/keen-shell-bridge"),
    )
    parser.add_argument("--shell", default=os.environ.get("KEEN_BRIDGE_SHELL") or pick_shell())
    args = parser.parse_args(argv)

    if args.port < 1 or args.port > 65535:
        sys.stderr.write("invalid --port\n")
        return 2

    ensure_dir(args.state_dir)
    bridge = Bridge(state_dir=args.state_dir, host=args.host, port=args.port, shell=args.shell)

    def _sig(_signum, _frame):
        bridge.request_shutdown()

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)
    bridge.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
