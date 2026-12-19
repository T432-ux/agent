"""Narrow SkyRUA adapter. Only existing RoboDojo sessions and task launches."""

from __future__ import annotations

import http.client
import json
import re
from threading import Lock
from urllib.parse import parse_qs, urlencode

RUN = r"[A-Za-z0-9_.-]{1,160}"
SIMPLE = {"/api/help", "/api/prompt", "/api/task", "/api/tasks", "/api/runs"}
READ = r"(?:state|cells|prompt|help|frame/(?:head|left_wrist|right_wrist)\.jpg|picture/\d+\.jpg)"
WRITE = r"(?:code|halt|finish|stop)"
APP_JSON = "application/json; charset=utf-8"


def packed(obj, code=200):
    return code, json.dumps(obj, ensure_ascii=False, allow_nan=False).encode(), APP_JSON


class Native:
    def __init__(self, port, key, tasks):
        self.port = port
        self.key = key
        self.tasks = set(tasks)
        self.known = set()
        self.lock = Lock()

    def _ask(self, path, data=None, timeout=8):
        if not self.port:
            raise ValueError("未配置 SkyRUA。可先使用本地仿真或实验回放。")
        # The operator fixes the loopback port at startup. Never follow redirects
        # or copy arbitrary target URLs, cookies, query keys or response headers.
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            headers = {"Content-Type": "application/json"}
            if self.key:
                headers["X-Board-Key"] = self.key
            body = (
                json.dumps(data, allow_nan=False).encode() if data is not None else None
            )
            conn.request(
                "POST" if data is not None else "GET", path, body=body, headers=headers
            )
            res = conn.getresponse()
            content = res.read(8_000_001)
            if len(content) > 8_000_000:
                raise ValueError("SkyRUA 回应过大")
            mime = res.getheader("content-type", APP_JSON).split(";")[0]
            if mime not in ("application/json", "image/jpeg", "text/plain"):
                raise ValueError("SkyRUA 返回了不支持的格式")
            return res.status, content, mime
        finally:
            conn.close()

    def _remember(self, listing):
        safe = []
        for run in listing.get("runs", []):
            name = run.get("name", "")
            if (
                run.get("robot")
                or run.get("kind")
                or run.get("task") not in self.tasks
                or not re.fullmatch(RUN, name)
                or name in (".", "..")
            ):
                continue
            with self.lock:
                self.known.add(name)
            safe.append({**run, "url": f"/s/{name}/"})
        return safe

    def get_json(self, path, timeout=5):
        code, data, _ = self._ask(path, timeout=timeout)
        if code != 200:
            raise ValueError(f"SkyRUA 返回 HTTP {code}")
        return json.loads(data)

    def listing(self):
        data = self.get_json("/api/runs")
        return {
            "runs": self._remember(data),
            "robots": [],
            "machines": data.get("machines", []),
        }

    def dispatch(self, path, query, body=None):
        get = body is None
        if get and path == "/api/runs":
            return packed(self.listing())
        if get and path == "/api/tasks":
            data = self.get_json(path)
            return packed(
                {
                    "tasks": {
                        k: v for k, v in data["tasks"].items() if k in self.tasks
                    },
                    "groups": [
                        {**g, "tasks": [t for t in g["tasks"] if t in self.tasks]}
                        for g in data["groups"]
                    ],
                }
            )
        if path == "/api/start" and not get:
            allowed = {"task", "seed", "layout", "count", "machine"}
            if body.keys() - allowed or body.get("task") not in self.tasks:
                raise ValueError("仅可启动 RoboDojo 仿真任务")
            if any(
                type(body.get(k, 0)) is not int for k in ("seed", "layout", "count")
            ):
                raise ValueError("场景参数须为整数")
            code, raw, _ = self._ask(path, body, timeout=50)
            data = json.loads(raw)
            if not data.get("ok"):
                return packed(
                    {"ok": False, "error": data.get("error", "SkyRUA 拒绝启动")}, code
                )
            runs = self._remember(data)
            if not runs:
                raise ValueError("SkyRUA 没有返回有效的仿真会话")
            return packed(
                {
                    "ok": True,
                    "runs": runs,
                    "run": runs[0],
                    "url": runs[0]["url"],
                    "note": data.get("note", ""),
                }
            )
        if not (get and path in SIMPLE):
            match = re.fullmatch(rf"/s/({RUN})/api/({READ if get else WRITE})", path)
            if not match:
                raise KeyError(path)
            name, op = match.groups()
            with self.lock:
                known = name in self.known
            if not known and not any(r["name"] == name for r in self.listing()["runs"]):
                raise KeyError(name)
            if op == "code":
                if not isinstance(body.get("code"), str):
                    raise ValueError("缺少 Python 代码")
                body = {"code": body["code"], "wait": False}
            elif not get:
                body = {}
        items = parse_qs(query)
        suffix = urlencode(
            {
                k: items[k][0]
                for k in (
                    "name",
                    "lang",
                    "quick",
                    "small",
                    "fast",
                    "rev",
                    "wait",
                    "any",
                )
                if k in items
            }
        )
        return self._ask(
            path + ("?" + suffix if suffix and get else ""),
            body,
            timeout=26 if get else 40,
        )
