"""Load each recipe's ingest script as a module, and a small in-memory stand-in for the project API."""
import importlib.util
import json
import os
import urllib.parse
import uuid

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(recipe):
    path = os.path.join(ROOT, "examples", recipe, "ingest.py")
    spec = importlib.util.spec_from_file_location(f"ingest_{recipe.replace('-', '_')}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def custom():
    return load("custom-desktop-task")


@pytest.fixture(scope="session")
def factory():
    return load("task-factory")


def verifiers_checkout():
    """A drums-verifiers checkout to test against, or None: DRUMS_VERIFIERS_DIR, else a sibling of this repo."""
    for d in (os.environ.get("DRUMS_VERIFIERS_DIR"), os.path.join(os.path.dirname(ROOT), "drums-verifiers")):
        if d and os.path.isfile(os.path.join(d, "src", "drums_tasks", "build.py")):
            return os.path.abspath(d)
    return None


class FakeProject:
    """The behaviour of the project routes the recipes rely on, as read from the console's route handlers: a name
    that exists gets its next version, a task key is unique (409 already_exists), the task list is paged and never
    carries content, and the stored body hash is computed by `hasher`."""

    def __init__(self, hasher, page=2):
        self.hasher, self.page = hasher, page
        self.environments, self.verifiers, self.tasks = [], [], []
        self.calls = []
        self.status = "active"
        self.fail_next_get = 0

    def transport(self, method, url, headers, data):
        u = urllib.parse.urlsplit(url)
        path = u.path.split("/projects/demo", 1)[1]
        query = dict(urllib.parse.parse_qsl(u.query))
        self.calls.append((method, path))
        assert headers["Authorization"] == "Bearer test-key"
        if method == "GET" and self.fail_next_get:
            self.fail_next_get -= 1
            return 503, b""
        body = json.loads(data) if data else None
        status, doc = self.route(method, path, query, body)
        return status, json.dumps(doc).encode()

    def route(self, method, path, query, body):
        if (method, path) == ("GET", ""):
            counts = {"environments": len(self.environments), "verifiers": len(self.verifiers),
                      "tasks": {s: {"total": sum(t["split"] == s for t in self.tasks), "ready": 0} for s in ("train", "validation", "held_out")}}
            return 200, {"project": {"slug": "demo", "status": self.status}, "counts": counts}
        if path in ("/environments", "/verifiers"):
            rows = self.environments if path == "/environments" else self.verifiers
            if method == "GET":
                return 200, {"items": list(reversed(rows))}
            version = max([r["version"] for r in rows if r["name"] == body["name"]], default=0) + 1
            row = {**body, "id": str(uuid.uuid4()), "version": version, "status": "draft"}
            rows.append(row)
            return 201, row
        if path == "/tasks" and method == "GET":
            start = int(query.get("cursor") or 0)
            rows = [{k: v for k, v in t.items() if k != "body"} for t in reversed(self.tasks)][start:start + self.page]
            more = start + self.page < len(self.tasks)
            return 200, {"items": rows, "next_cursor": str(start + self.page) if more else None}
        if path == "/tasks" and method == "POST":
            if any(t["key"] == body["key"] for t in self.tasks):
                return 409, {"error": "exists", "code": "invalid_state", "request_id": "req_1", "details": {"reason": "already_exists"}}
            row = {**body, "id": str(uuid.uuid4()), "status": "draft", "family": body.get("family"), "seed": body.get("seed"), "body_sha256": self.hasher(body["body"])}
            self.tasks.append(row)
            return 201, {k: v for k, v in row.items() if k != "body"}
        return 404, {"error": "not found", "code": "not_found", "request_id": "req_2"}

    def writes(self):
        return [c for c in self.calls if c[0] != "GET"]
