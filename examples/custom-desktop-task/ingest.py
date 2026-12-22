#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Bring your own desktop tasks into a Drums project.

    export DRUMS_API_KEY=...        # a workspace API key with the scopes projects:read and projects:write
    uv run ingest.py --workspace <workspace> --project <project> --dry-run
    uv run ingest.py --workspace <workspace> --project <project>

Reads tasks.json beside this file (one environment, one verifier, a few tasks) and creates what is missing in the
project through the Drums project HTTP API. Running it again creates nothing: a record that already matches is left
alone, and a task whose key exists with other content is reported as a conflict, because the API cannot edit a task.

    --task KEY        only this task (repeatable)
    --split SPLIT     only the tasks of this split: train, validation or held_out
    --file PATH       another task file in the same format

Copy this folder, change tasks.json, and run it. The README explains every field.
"""
from __future__ import annotations

import argparse
import decimal
import hashlib
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# ==== BEGIN shared: Drums project API client (identical in every recipe; tests/test_shared_block.py checks) ====
#
# The Drums Python SDK (drums-sdk 0.6.6) has no Python calls for projects, environments, verifiers or tasks; its
# `drums` command line has them (`drums tasks add` reads this cookbook's task files). A recipe stays one Python file,
# so it talks to the project HTTP API directly. Standard library only.
#
#   GET  <base>/api/w/<workspace>/projects/<project>                  the project and its counts
#   GET  .../environments   POST .../environments                     a name that exists gets its next version
#   GET  .../verifiers      POST .../verifiers                        the same
#   GET  .../tasks?limit=200&cursor=...   POST .../tasks              a task key can be used once in a project
#
# Nothing can be edited or deleted through this API, so "run it twice" is made safe here: every write is preceded
# by a read, and a record that already matches is left alone.

DEFAULT_BASE_URL = "https://console.drums.run"
USER_AGENT = "drums-cookbook/0.1"
SPLITS = ("train", "validation", "held_out")
KEY_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,200}$")
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
INSTRUCTION_MAX = 20_000
TITLE_MAX = 200
TASK_JSON_BYTES_MAX = 262_144
# What JavaScript's String.prototype.trim removes; the API trims an instruction before it hashes it.
JS_WHITESPACE = "\t\n\x0b\x0c\r \xa0                　﻿"
DRAFT_NOTE = (
    'Tasks are saved as "draft". Nothing on the platform runs a task\'s verifier check yet, so they stay draft and a '
    "task-set version cannot be frozen from them. See the Evaluation section of this recipe's README."
)


class ApiError(Exception):
    """A reply that was not 2xx. `code`, `request_id` and `details` come from the API's JSON error body."""

    def __init__(self, status, message, code=None, request_id=None, details=None, method="", path=""):
        super().__init__(message)
        self.status, self.message, self.code, self.request_id, self.details = status, message, code, request_id, details
        self.method, self.path = method, path

    def __str__(self):
        tail = f" (request_id {self.request_id})" if self.request_id else ""
        return f"{self.method} {self.path}: {self.status} {self.code or ''} {self.message}{tail}".replace("  ", " ")


def _js_number(x):
    """A number as JavaScript's JSON.stringify writes it, so a hash computed here equals the one the API stores."""
    if isinstance(x, int):
        if abs(x) > 2**53 - 1:
            raise ValueError(f"integer {x} is outside JavaScript's safe range and cannot be hashed reliably")
        return str(x)
    if not math.isfinite(x):
        raise ValueError("NaN and Infinity are not JSON")
    if x == 0:
        return "0"
    sign, digits, exp = decimal.Decimal(repr(x)).as_tuple()
    digits = list(digits)
    while len(digits) > 1 and digits[-1] == 0:
        digits.pop()
        exp += 1
    s = "".join(map(str, digits))
    k, n = len(s), len(s) + exp  # value = 0.s * 10**n
    if k <= n <= 21:
        out = s + "0" * (n - k)
    elif 0 < n <= 21:
        out = s[:n] + "." + s[n:]
    elif -6 < n <= 0:
        out = "0." + "0" * (-n) + s
    else:
        e = n - 1
        out = (s if k == 1 else s[0] + "." + s[1:]) + "e" + ("+" if e >= 0 else "-") + str(abs(e))
    return ("-" if sign else "") + out


def _js_string(s):
    """A string as JavaScript's JSON.stringify writes it, with every non-ASCII UTF-16 code unit as \\uXXXX.
    (json.dumps with ensure_ascii would also escape U+007F, which JavaScript leaves as it is.)"""
    def units(m):
        raw = m.group(0).encode("utf-16-be", "surrogatepass")
        return "".join(f"\\u{int.from_bytes(raw[i:i + 2], 'big'):04x}" for i in range(0, len(raw), 2))

    return re.sub(r"[^\x00-\x7f]", units, json.dumps(s, ensure_ascii=False))


def canonical_json(value):
    """The canonical JSON text the Drums API hashes (packages/contracts canonical-json): keys sorted by UTF-16 code
    unit, no whitespace, non-ASCII escaped as \\uXXXX, numbers in JavaScript's form."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return _js_string(value)
    if isinstance(value, (int, float)):
        return _js_number(value)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(canonical_json(v) for v in value) + "]"
    if isinstance(value, dict):
        for k in value:
            if not isinstance(k, str):
                raise ValueError(f"object key {k!r} is not a string")
        keys = sorted(value, key=lambda k: k.encode("utf-16-be", "surrogatepass"))
        return "{" + ",".join(_js_string(k) + ":" + canonical_json(value[k]) for k in keys) + "}"
    raise ValueError(f"{type(value).__name__} is not JSON")


def task_body_sha256(body):
    """`tasks.body_sha256`: sha256 of the canonical JSON of {instruction, setup, expected}, instruction trimmed."""
    doc = {"instruction": body["instruction"].strip(JS_WHITESPACE), "setup": body.get("setup") or {}, "expected": body.get("expected") or {}}
    return hashlib.sha256(canonical_json(doc).encode("utf-8")).hexdigest()


def json_bytes(value):
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def check_base_url(base_url):
    """The key travels in a header: refuse plain http to anything but this machine."""
    u = urllib.parse.urlsplit(base_url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError(f"--base-url {base_url!r}: expected http(s)://host[:port]")
    if u.scheme == "http" and u.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError(f"--base-url {base_url!r}: plain http is allowed for localhost only; the API key would travel unencrypted")
    return base_url.rstrip("/")


def urllib_transport(method, url, headers, data, timeout=60):
    """-> (status, body bytes). Redirects are not followed: a redirect would resend the key to another URL."""

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class ProjectApi:
    """One project's routes. `transport(method, url, headers, data) -> (status, bytes)` is replaceable for tests."""

    def __init__(self, base_url, workspace, project, key, transport=urllib_transport, sleep=time.sleep):
        self.root = f"{check_base_url(base_url)}/api/w/{urllib.parse.quote(workspace, safe='')}/projects/{urllib.parse.quote(project, safe='')}"
        self._key, self._transport, self._sleep = key, transport, sleep

    def call(self, method, path="", body=None):
        headers = {"Authorization": f"Bearer {self._key}", "Accept": "application/json", "User-Agent": USER_AGENT}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        # Only reads are retried. A write whose reply was lost is settled by running the script again.
        tries = 4 if method == "GET" else 1
        for attempt in range(tries):
            last = attempt == tries - 1
            try:
                status, raw = self._transport(method, self.root + path, headers, data)
            except (urllib.error.URLError, OSError) as e:
                if last:
                    raise ApiError(0, f"could not reach the server: {getattr(e, 'reason', e)}", method=method, path=path) from None
                self._sleep(2**attempt)
                continue
            if status in (502, 503, 504) and not last:
                self._sleep(2**attempt)
                continue
            break
        try:
            doc = json.loads(raw) if raw else None
        except ValueError:
            doc = None
        if 200 <= status < 300:
            return doc
        doc = doc if isinstance(doc, dict) else {}
        raise ApiError(status, str(doc.get("error") or "the server did not send a JSON error"), doc.get("code"), doc.get("request_id"), doc.get("details"), method, path)

    def project(self):
        return self.call("GET")

    def environments(self):
        return self.call("GET", "/environments")["items"]

    def verifiers(self):
        return self.call("GET", "/verifiers")["items"]

    def tasks(self):
        """Every task's metadata (never its content), following next_cursor to the end."""
        out, cursor = [], None
        while True:
            q = {"limit": "200", **({"cursor": cursor} if cursor else {})}
            page = self.call("GET", "/tasks?" + urllib.parse.urlencode(q))
            out += page["items"]
            cursor = page.get("next_cursor")
            if not cursor:
                return out


def latest_named(rows, name):
    """The highest version of `name` that is still usable, or None."""
    live = [r for r in rows if r["name"] == name and r.get("status") not in ("retired", "failed")]
    return max(live, key=lambda r: r["version"]) if live else None


def environment_matches(row, want):
    return all(row.get(f) == want[f] for f in ("kind", "backend", "recipe", "network"))


def verifier_matches(row, want):
    return all(row.get(f) == want[f] for f in ("kind", "spec"))


def task_problem(task):
    """Why the API would refuse this task, or None. Checked before anything is sent."""
    if not KEY_PATTERN.match(task["key"]):
        return "key must be 1 to 200 characters from letters, digits and . _ : -"
    if not 1 <= len(task["title"].strip()) <= TITLE_MAX:
        return f"title must be 1 to {TITLE_MAX} characters"
    if task["split"] not in SPLITS:
        return f"split must be one of {', '.join(SPLITS)}"
    n = len(task["body"]["instruction"].strip(JS_WHITESPACE))
    if not 1 <= n <= INSTRUCTION_MAX:
        return f"instruction must be 1 to {INSTRUCTION_MAX} characters (it has {n})"
    for part in ("setup", "expected"):
        size = json_bytes(task["body"].get(part) or {})
        if size > TASK_JSON_BYTES_MAX:
            return f"{part} is {size} bytes of JSON; the limit is {TASK_JSON_BYTES_MAX}"
    return None


def classify_task(existing, task, environment_id, verifier_id):
    """What to do with one planned task given the row that already has its key (or None).
    -> ("create" | "unchanged" | "conflict", reason)"""
    if existing is None:
        return "create", ""
    if existing["split"] != task["split"]:
        return "conflict", f"key exists in split {existing['split']}; a split cannot be changed"
    if existing.get("body_sha256") != task_body_sha256(task["body"]):
        return "conflict", "key exists with different content; the API cannot edit a task"
    if environment_id is not None and (existing["environment_id"] != environment_id or existing["verifier_id"] != verifier_id):
        return "conflict", "key exists with this content but is bound to another environment or verifier version"
    return "unchanged", ""


def ensure_named(api, what, want, matches, dry_run, out):
    """Reuse the newest version of an environment or verifier when it matches, else create the next version."""
    rows = api.environments() if what == "environment" else api.verifiers()
    row = latest_named(rows, want["name"])
    if row is not None and matches(row, want):
        out(f"{what:<12} {want['name']} v{row['version']}  unchanged  {row['id']}")
        return row, "unchanged"
    why = "" if row is None else f"  (v{row['version']} differs)"
    if dry_run:
        out(f"{what:<12} {want['name']} v{(row['version'] if row else 0) + 1}  would create{why}")
        return None, "would create"
    made = api.call("POST", f"/{what}s", want)
    out(f"{what:<12} {made['name']} v{made['version']}  created{why}  {made['id']}")
    return made, "created"


def ingest(api, plan, dry_run=False, out=print):
    """Bring a project to `plan` = {"environment": {...}, "verifier": {...}, "tasks": [...]}.
    -> counts {"created", "unchanged", "conflict", "skipped"} over the tasks. Prints one line per record."""
    if not NAME_PATTERN.match(plan["environment"]["name"]) or not NAME_PATTERN.match(plan["verifier"]["name"]):
        raise ValueError("environment and verifier names: lower-case letters, digits and hyphens, at most 64")
    seen = set()
    for t in plan["tasks"]:
        if t["key"] in seen:
            raise ValueError(f"task key {t['key']!r} appears twice in the plan")
        seen.add(t["key"])

    got = api.project()
    p, c = got["project"], got["counts"]
    out(f"{'project':<12} {p['slug']}  status {p['status']}  environments {c['environments']}  verifiers {c['verifiers']}  "
        + "  ".join(f"{s} {c['tasks'][s]['total']}" for s in SPLITS))
    if p["status"] != "active":
        raise ValueError(f"project {p['slug']} is {p['status']}; nothing can be added to it")

    env, _ = ensure_named(api, "environment", plan["environment"], environment_matches, dry_run, out)
    ver, _ = ensure_named(api, "verifier", plan["verifier"], verifier_matches, dry_run, out)
    env_id, ver_id = (env or {}).get("id"), (ver or {}).get("id")

    by_key = {t["key"]: t for t in api.tasks()}
    counts = {"created": 0, "unchanged": 0, "conflict": 0, "skipped": 0}
    for task in plan["tasks"]:
        label = f"{'task':<12} {task['key']}  {task['split']}"
        problem = task_problem(task)
        if problem:
            counts["skipped"] += 1
            out(f"{label}  SKIPPED  {problem}")
            continue
        existing = by_key.get(task["key"])
        # In a dry run an environment or verifier that would be created has no id yet; a task that exists is then
        # compared by content only.
        bound = env_id is not None and ver_id is not None
        action, reason = classify_task(existing, task, env_id if bound else None, ver_id if bound else None)
        if action == "unchanged":
            counts["unchanged"] += 1
            out(f"{label}  unchanged  {existing['status']}  {existing['id']}")
        elif action == "conflict":
            counts["conflict"] += 1
            out(f"{label}  CONFLICT  {reason}  {existing['id']}")
        elif dry_run:
            counts["created"] += 1
            out(f"{label}  would create")
        else:
            body = {k: task[k] for k in ("key", "title", "split", "family", "seed", "body") if task.get(k) is not None}
            try:
                made = api.call("POST", "/tasks", {**body, "environment_id": env_id, "verifier_id": ver_id})
            except ApiError as e:
                if e.status == 409 and (e.details or {}).get("reason") == "already_exists":
                    counts["conflict"] += 1
                    out(f"{label}  CONFLICT  the key was taken while this script ran; run it again")
                    continue
                raise
            if made.get("body_sha256") != task_body_sha256(task["body"]):
                counts["conflict"] += 1
                out(f"{label}  CONFLICT  created as {made['id']}, but the stored content hash differs from the local one; "
                    "a second run will not recognise this task. Please report this.")
                continue
            counts["created"] += 1
            out(f"{label}  created  {made['status']}  {made['id']}")
    verb = "would create" if dry_run else "created"
    out(f"{'summary':<12} {verb} {counts['created']}, unchanged {counts['unchanged']}, conflicts {counts['conflict']}, skipped {counts['skipped']}")
    out(f"{'note':<12} {DRAFT_NOTE}")
    return counts


def add_connection_arguments(ap):
    ap.add_argument("--workspace", required=True, help="workspace slug, as in the console URL /w/<workspace>")
    ap.add_argument("--project", required=True, help="project slug, as in the console URL /w/<workspace>/projects/<project>")
    ap.add_argument("--base-url", default=os.environ.get("DRUMS_BASE_URL", DEFAULT_BASE_URL), help=f"where the console is served (default {DEFAULT_BASE_URL}, or DRUMS_BASE_URL)")
    ap.add_argument("--dry-run", action="store_true", help="read the project and print what would be created; send no write")


def api_from_arguments(args):
    key = os.environ.get("DRUMS_API_KEY", "").strip()
    if not key:
        raise ValueError("set DRUMS_API_KEY to a workspace API key with the scopes projects:read and projects:write")
    return ProjectApi(args.base_url, args.workspace, args.project, key)


def run(main_body):
    """Run a recipe's main and turn its errors into exit codes: 0 done, 1 conflicts or skipped tasks, 2 stopped."""
    try:
        counts = main_body()
    except ApiError as e:
        print(f"stopped: {e}", file=sys.stderr)
        if e.status == 401:
            print("hint: the key is wrong, revoked or expired.", file=sys.stderr)
        elif e.status == 403:
            print("hint: the key needs the scopes projects:read and projects:write.", file=sys.stderr)
        elif e.status == 404:
            print("hint: check --workspace and --project (both are slugs), and that the key belongs to this workspace.", file=sys.stderr)
        if e.details:
            print(f"details: {json.dumps(e.details)[:2000]}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"stopped: {e}", file=sys.stderr)
        return 2
    return 1 if counts and (counts["conflict"] or counts["skipped"]) else 0


# ==== END shared ====

# ---- this recipe ------------------------------------------------------------------------------------------------

HERE = os.path.dirname(os.path.abspath(__file__))


def load_task_file(path):
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    for part in ("environment", "verifier", "tasks"):
        if part not in doc:
            raise ValueError(f"{path}: missing {part!r}")
    if not isinstance(doc["tasks"], list) or not doc["tasks"]:
        raise ValueError(f"{path}: tasks must be a list with at least one task")
    return doc


def task_from_entry(entry):
    """One entry of tasks.json -> the task the API takes. The instruction lives once, in the desktop task; the
    desktop task goes into the body's setup whole, which is what a Drums desktop host creates the episode from."""
    for field in ("key", "title", "split", "osworld_task"):
        if field not in entry:
            raise ValueError(f"task {entry.get('key', '?')!r}: missing {field!r}")
    desktop_task = entry["osworld_task"]
    for field in ("id", "instruction", "evaluator"):
        if field not in desktop_task:
            raise ValueError(f"task {entry['key']!r}: osworld_task is missing {field!r}")
    return {
        "key": entry["key"],
        "title": entry["title"],
        "split": entry["split"],
        "family": entry.get("family"),
        "seed": entry.get("seed"),
        "body": {"instruction": desktop_task["instruction"], "setup": {"osworld_task": desktop_task}, "expected": entry.get("expected") or {}},
    }


def build_plan(doc, only_keys=(), only_split=None):
    """The task file -> the plan `ingest` takes, narrowed by --task and --split. An unknown --task is an error."""
    tasks = [task_from_entry(e) for e in doc["tasks"]]
    known = {t["key"] for t in tasks}
    unknown = [k for k in only_keys if k not in known]
    if unknown:
        raise ValueError(f"--task {', '.join(unknown)}: not in the task file (it has {', '.join(sorted(known))})")
    if only_keys:
        tasks = [t for t in tasks if t["key"] in set(only_keys)]
    if only_split:
        tasks = [t for t in tasks if t["split"] == only_split]
    env, ver = doc["environment"], doc["verifier"]
    return {
        "environment": {"name": env["name"], "kind": env["kind"], "backend": env["backend"], "recipe": env.get("recipe") or {}, "network": env.get("network") or {"mode": "off"}},
        "verifier": {"name": ver["name"], "kind": ver["kind"], "spec": ver["spec"]},
        "tasks": tasks,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_connection_arguments(ap)
    ap.add_argument("--task", action="append", default=[], metavar="KEY", help="only this task key (repeatable)")
    ap.add_argument("--split", choices=SPLITS, help="only the tasks of this split")
    ap.add_argument("--file", default=os.path.join(HERE, "tasks.json"), help="the task file (default: tasks.json beside this script)")
    args = ap.parse_args(argv)

    def body():
        plan = build_plan(load_task_file(args.file), args.task, args.split)
        if not plan["tasks"]:
            raise ValueError("no task is left after --task and --split")
        return ingest(api_from_arguments(args), plan, dry_run=args.dry_run)

    return run(body)


if __name__ == "__main__":
    sys.exit(main())
