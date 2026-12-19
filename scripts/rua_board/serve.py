"""Agent-RUA workbench. Loopback only. No robot endpoint, shell or host eval."""

from __future__ import annotations

import argparse
import contextlib
import csv
import http.client
import json
import mimetypes
import re
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from archive import Archive
from diagnose import audit
from native import RUN, Native, packed
from prepare import CACHE, RUNTIME_FILES
from score import evaluate, template

HERE = Path(__file__).resolve().parent
WEB = HERE / "web"
SKY = HERE / "skyrua"
PROBE = HERE.parents[1] / "docs/agent-rua/workbench/grip"
WRIST = re.compile(
    r"/probe/(?:orange|green|blue)-[01]-(?:steady|dim|background|slip|drop|mixed)\.jpg"
)
MIMES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".wasm": "application/wasm",
    ".svg": "image/svg+xml",
    ".py": "text/plain; charset=utf-8",
}
SESSION = re.compile(
    r"/work/([0-9a-f]{16})/(state|export|begin|invoke|complete|halt|finish|close|manual|text|frame/[a-z]+\.jpg)"
)
VIDEO = re.compile(r"/media/([a-z0-9-]+\.\d+)/(head|left_wrist|right_wrist)\.mp4")
TRACE = re.compile(r"/trace/([a-z0-9-]+\.\d+)")
NATIVE_FILES = {
    "start.js",
    "common.js",
    "common.css",
    "board.js",
    "board.css",
    "lobby.js",
    "lobby.css",
}
LOCAL_FILES = {p.name for p in WEB.iterdir() if p.is_file() and p.suffix in MIMES}


def asset(path):
    return (
        200,
        path.read_bytes(),
        MIMES.get(
            path.suffix,
            mimetypes.guess_type(path.name)[0] or "application/octet-stream",
        ),
    )


def number(body, key, maximum):
    n = body.get(key, 0)
    if type(n) is not int or not 0 <= n <= maximum:
        raise ValueError(f"{key} 须为 0 到 {maximum} 的整数")
    return n


class Board:
    def __init__(self, port=None, key="", model=None):
        self.archive = Archive()
        self.audit = audit()
        self.snapshot = json.loads((HERE / "sources/snapshot.json").read_bytes())
        names = {name for name in self.snapshot["tasks"]}
        names.update(
            k + "_random" for k, v in self.snapshot["tasks"].items() if "random" in v
        )
        self.native = Native(port, key, names)
        self.model = model
        self.local = {}
        self.lock = threading.Lock()
        self.notice = ""
        try:
            import practice

            self.practice = practice
        except (ImportError, OSError) as exc:
            self.practice = None
            self.notice = f"本地仿真依赖不可用 · {exc}"

    def close(self):
        with self.lock:
            tables = list(self.local.values())
        for session in tables:
            session.interrupt(True)
        for session in tables:
            session.thread.join(timeout=3)

    def sessions(self):
        with self.lock:
            return [
                {
                    "id": r.id,
                    "task": r.name,
                    "seed": r.seed,
                    "layout": r.layout,
                    "phase": r.phase,
                    "verdict": r.result,
                    "seq": r.obs.get("seq", 0),
                }
                for r in reversed(list(self.local.values()))
                if r.phase != "closed"
            ]

    def start(self, body):
        if not self.practice:
            raise ValueError(self.notice)
        task = body["task"]
        if task not in self.practice.TASKS:
            raise ValueError("没有这个练习")
        seed, layout = number(body, "seed", 2), number(body, "layout", 49)
        count = number(body, "count", 2) if "count" in body else 1
        if count not in (1, 2) or layout + count > 50:
            raise ValueError("双栏需要两个连续的可用布局")
        result = []
        with self.lock:
            # Keep recent outcomes but free renderers after a verdict.
            for ident, table in list(self.local.items()):
                if table.phase == "closed" or (
                    len(self.local) >= 20 and table.phase in ("over", "failed")
                ):
                    table.interrupt(True)
                    self.local.pop(ident)
            if (
                sum(r.phase not in ("over", "failed") for r in self.local.values())
                + count
                > 6
            ):
                raise ValueError("已有多个练习，请先在「运行中」关闭闲置对局")
            for i in range(count):
                table = self.practice.Practice(task, seed, layout + i, self.model)
                self.local[table.id] = table
                result.append(table.id)
        return packed({"ids": result})

    def session(self, ident, action, body, query):
        with self.lock:
            table = self.local[ident]
        if body is None:
            if action in ("state", "export"):
                return packed(
                    table.status(
                        parse_qs(query).get("since", [None])[0], action == "export"
                    )
                )
            if action.startswith("frame/"):
                return 200, table.frames[action[6:-4]], "image/jpeg"
        elif action == "begin":
            return packed(table.begin(body["code"]))
        elif action == "complete":
            return packed(
                table.complete(
                    body["token"],
                    body.get("output", ""),
                    body.get("error", ""),
                    body.get("images", []),
                )
            )
        elif action == "invoke":
            op, args = body.get("op"), body.get("args")
            if op not in (
                "state",
                "camera",
                "look",
                "image",
                "task",
                "to_world",
                "to_pixel",
                "goto",
                "gripper",
                "home",
                "wait",
                "place",
                "regions",
            ) or not isinstance(args, dict):
                raise ValueError("无效的本地 API")
            return packed({"value": table.request(op, args, body["token"])})
        elif action in ("manual", "text", "finish"):
            return packed(table.request(action, body))
        elif action in ("halt", "close"):
            return packed(table.interrupt(action == "close"))
        raise KeyError(action)

    def dispatch(self, url, body):
        p = url.path
        if body is None:
            if p == "/":
                return asset(WEB / "index.html")
            if p in ("/license/skyrua", "/license/notice", "/license/robodojo"):
                doc = {
                    "/license/skyrua": SKY / "LICENSE",
                    "/license/notice": SKY / "NOTICE",
                    "/license/robodojo": HERE / "sources/ROBODOJO-LICENSE",
                }[p]
                return 200, doc.read_bytes(), "text/plain; charset=utf-8"
            if p.startswith("/ui/") and p[4:] in LOCAL_FILES:
                return asset(WEB / p[4:])
            if p.startswith("/runtime/") and p[9:] in RUNTIME_FILES:
                return asset(CACHE / "pyodide" / p[9:])
            if p.startswith("/static/") and p[8:] in NATIVE_FILES:
                return asset(SKY / p[8:])
            if p in ("/two/", "/sky/") or re.fullmatch(rf"/s/{RUN}/", p):
                if not self.native.port:
                    raise ValueError("请先配置 SkyRUA 端口")
                page = "lobby.html" if p == "/sky/" else "board.html"
                raw = (SKY / page).read_text(encoding="utf8")
                raw = raw.replace(
                    "</head>", '<link rel="stylesheet" href="/ui/native.css"></head>'
                )
                if page == "lobby.html":
                    raw = raw.replace(
                        '<h1 id="title"',
                        '<a class="button" href="/">← Agent-RUA</a><h1 id="title"',
                    )
                return 200, raw.encode(), MIMES[".html"]
            if p == "/work/init":
                ready = all((CACHE / "pyodide" / k).is_file() for k in RUNTIME_FILES)
                return packed(
                    {
                        "runtime": ready,
                        "tasks": self.practice.TASKS if self.practice else {},
                        "native": bool(self.native.port),
                        "notice": self.notice,
                        "model": self.model,
                        "records": list(self.archive.index.values()),
                        "sessions": self.sessions(),
                        "snapshot": self.snapshot,
                        "audit": self.audit,
                    }
                )
            if p == "/work/list":
                return packed(self.sessions())
            if p == "/work/probe":
                with (PROBE / "measurements.csv").open(
                    encoding="utf-8", newline=""
                ) as f:
                    return packed(list(csv.DictReader(f)))
            if p == "/probe/measurements.csv":
                return (
                    200,
                    (PROBE / "measurements.csv").read_bytes(),
                    "text/csv; charset=utf-8",
                )
            if WRIST.fullmatch(p):
                return 200, (PROBE / "wrist" / p[7:]).read_bytes(), "image/jpeg"
            if p == "/work/template.csv":
                return (
                    200,
                    template(self.snapshot).encode("utf-8-sig"),
                    "text/csv; charset=utf-8",
                )
            trace = TRACE.fullmatch(p)
            if trace:
                return packed(self.archive.trace(trace[1]))
        elif p == "/work/start":
            return self.start(body)
        elif p == "/work/compare":
            return packed(evaluate(body["csv"], self.snapshot))
        match = SESSION.fullmatch(p)
        if match:
            return self.session(*match.groups(), body, url.query)
        if p.startswith(("/s/", "/api/")):
            return self.native.dispatch(p, url.query, body)
        raise KeyError(p)


def byte_range(header, size):
    if not header:
        return 0, size - 1
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
    if not match or not any(match.groups()):
        raise ValueError("Invalid Range")
    if not match[1]:
        first, last = max(0, size - int(match[2])), size - 1
    else:
        first = int(match[1])
        last = min(int(match[2]), size - 1) if match[2] else size - 1
    if first > last or first >= size:
        raise ValueError("Range outside video")
    return first, last


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        if getattr(self.server, "verbose", False):
            super().log_message(fmt, *args)

    def headers_for(self, mime, size):
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Cache-Control",
            "private, max-age=86400"
            if self.path.startswith(("/runtime/", "/media/"))
            else "no-store",
        )
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
            "img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'wasm-unsafe-eval'; worker-src 'self'; connect-src 'self'",
        )
        self.end_headers()

    def emit(self, code, data, kind):
        # A cancelled cell terminates its worker, including an in-flight
        # synchronous fetch. The simulator has already revoked the token.
        with contextlib.suppress(
            BrokenPipeError, ConnectionResetError, ConnectionAbortedError
        ):
            self.send_response(code)
            self.headers_for(kind, len(data))
            if self.command != "HEAD":
                self.wfile.write(data)

    def stream(self, src):
        length = src.stat().st_size
        partial = self.headers.get("Range")
        try:
            first, last = byte_range(partial, length)
        except ValueError:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{length}")
            self.headers_for("video/mp4", 0)
            return
        self.send_response(206 if partial else 200)
        self.send_header("Accept-Ranges", "bytes")
        if partial:
            self.send_header("Content-Range", f"bytes {first}-{last}/{length}")
        todo = last - first + 1
        self.headers_for("video/mp4", todo)
        if self.command == "HEAD":
            return
        with src.open("rb") as f:
            f.seek(first)
            while todo:
                chunk = f.read(min(todo, 131072))
                if not chunk:
                    break
                self.wfile.write(chunk)
                todo -= len(chunk)

    def handle_route(self):
        self.connection.settimeout(75)
        url = urlsplit(self.path)
        port = self.server.server_port
        host = self.headers.get("Host")
        if (
            host not in (f"localhost:{port}", f"127.0.0.1:{port}")
            or url.netloc
            or url.scheme
        ):
            return self.emit(*packed({"error": "Forbidden host"}, 403))
        try:
            body = None
            if self.command == "POST":
                if (
                    self.headers.get("Origin") != "http://" + host
                    or self.headers.get_content_type() != "application/json"
                    or self.headers.get("Transfer-Encoding")
                ):
                    return self.emit(
                        *packed({"error": "Forbidden origin or type"}, 403)
                    )
                n = int(self.headers.get("Content-Length", "0"))
                if (
                    not 0
                    < n
                    <= (
                        3_000_000
                        if url.path.endswith("/complete") or url.path == "/work/compare"
                        else 131072
                    )
                ):
                    raise ValueError("请求大小无效")
                body = json.loads(self.rfile.read(n))
                if not isinstance(body, dict):
                    raise ValueError("需要 JSON 对象")
            if body is None and (video := VIDEO.fullmatch(url.path)):
                return self.stream(self.server.board.archive.media[video.groups()])
            self.emit(*self.server.board.dispatch(url, body))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except (FileNotFoundError, KeyError):
            self.emit(
                *packed({"ok": False, "error": "资源或会话不存在，返回大厅后刷新"}, 404)
            )
        except (
            ValueError,
            TypeError,
            ArithmeticError,
            RuntimeError,
            RecursionError,
        ) as exc:
            self.emit(*packed({"ok": False, "error": str(exc)[:420]}, 400))
        except (OSError, http.client.HTTPException) as exc:
            self.emit(
                *packed(
                    {"ok": False, "error": f"服务不可用 · {type(exc).__name__}"}, 502
                )
            )

    do_GET = do_HEAD = do_POST = handle_route


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18749)
    parser.add_argument(
        "--open", action="store_true", help="Open the local page in the default browser"
    )
    parser.add_argument(
        "--skyrua-port",
        type=int,
        help="Loopback port of a simulation board or forwarded tunnel",
    )
    parser.add_argument("--skyrua-key-file", type=Path)
    parser.add_argument("--model", choices=["4b", "27b"])
    parser.add_argument(
        "--server", type=Path, help="Previously verified model server.json"
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    if args.server and not args.model:
        parser.error("--server requires --model")
    if args.skyrua_port is not None and (
        not 1 <= args.skyrua_port <= 65535 or args.skyrua_port == args.port
    ):
        parser.error("Invalid SkyRUA port")
    if args.open:
        import webbrowser

        if not (args.model or args.skyrua_port):
            # A second double click should return to the active desk.
            probe = http.client.HTTPConnection("127.0.0.1", args.port, timeout=2)
            try:
                probe.request("GET", "/ui/mark.svg")
                if probe.getresponse().read(4096) == (WEB / "mark.svg").read_bytes():
                    webbrowser.open(f"http://127.0.0.1:{args.port}/")
                    return
            except (OSError, http.client.HTTPException):
                pass
            finally:
                probe.close()
    key = (
        args.skyrua_key_file.read_text(encoding="utf8").strip()
        if args.skyrua_key_file
        else ""
    )
    board = Board(args.skyrua_port, key, args.model)
    service = contextlib.nullcontext()
    if args.model:
        if board.practice is None:
            parser.error(board.notice)
        from console import service as models

        service = models(args.model, args.server)
    with service, ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.board, server.verbose = board, args.verbose

        def shutdown(*_):
            threading.Thread(target=server.shutdown, daemon=True).start()

        for s in (signal.SIGINT, signal.SIGTERM):
            signal.signal(s, shutdown)
        print(f"Agent-RUA  http://127.0.0.1:{server.server_port}/", flush=True)
        if board.notice:
            print(board.notice, flush=True)
        if args.open:
            webbrowser.open(f"http://127.0.0.1:{server.server_port}/")
        try:
            server.serve_forever(poll_interval=0.25)
        finally:
            board.close()


if __name__ == "__main__":
    main()
