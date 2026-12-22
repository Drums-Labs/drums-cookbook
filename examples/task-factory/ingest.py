#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   # The task factory's own pins (drums-verifiers t6/requirements-factory.txt). A build is byte-identical only with these.
#   "openpyxl==3.1.5",
#   "python-docx==1.2.0",
#   "python-pptx==1.0.2",
#   "pillow==11.0.0",
#   "lxml==6.1.3",
# ]
# ///
"""Generated desktop tasks from the Drums task factory, into a Drums project.

    git clone https://github.com/Drums-Labs/drums-verifiers && git -C drums-verifiers checkout 5420474564e3985ab30b50b523abe31b22d54c4c
    export DRUMS_VERIFIERS_DIR=$PWD/drums-verifiers
    export DRUMS_API_KEY=...        # a workspace API key with the scopes projects:read and projects:write

    uv run ingest.py --list-families
    uv run ingest.py --workspace <workspace> --project <project> --seed <seed A> --split train    --task files_move_ext:0-7 --dry-run
    uv run ingest.py --workspace <workspace> --project <project> --seed <seed A> --split train    --task files_move_ext:0-7
    uv run ingest.py --workspace <workspace> --project <project> --seed <seed B> --split held_out --task files_move_ext:8-11

The factory (the drums_tasks package in drums-verifiers, Apache-2.0) builds each task from (seed, family, index). This
script builds the tasks you select from a checkout at the pinned commit and creates one environment, one verifier and
one task per variant through the Drums project HTTP API. Only the task is uploaded: the factory's scripted solutions
never leave your machine.

    --task FAMILY[:INDEX | :FIRST-LAST]   which variants (repeatable); a bare family is its index 0
    --split SPLIT                         where they go: train (default), validation or held_out
    --seed N                              the seed they are built from; held_out needs a seed no other split uses.
                                          The seed is stored on every task (README: "What the seal does not hide")
    --source PATH                         the drums-verifiers checkout (or DRUMS_VERIFIERS_DIR)

Running it again creates nothing. Held-out variants that share a seed, an instruction, a seeded file or their
parameters with a train or validation variant of the project are refused before anything is sent.
"""
from __future__ import annotations

import argparse
import decimal
import hashlib
import json
import math
import os
import re
import subprocess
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

VERIFIERS_REPO = "https://github.com/Drums-Labs/drums-verifiers"
VERIFIERS_COMMIT = "5420474564e3985ab30b50b523abe31b22d54c4c"
VERIFIERS_LICENCE = "Apache-2.0"
GENERATOR_VERSION = "t6-factory-3"
VERIFIER_NAME = "drums_t6"
VERIFIER_PATH = "src/drums_tasks/verifier/drums_t6.py"
# sha256 of VERIFIER_PATH at VERIFIERS_COMMIT
VERIFIER_SHA256 = "27adcd4c0a41283a03a5339016c5f3b39d25bd5c9a40de9587fdaf2080016af7"
# Families the factory's own audit (docs/task-library.md, verdict "park") keeps out of every pool: their apps
# (Chrome, GIMP, VS Code) are not proven on Drums desktops.
PARKED_FAMILIES = frozenset({
    "chrome_bookmark", "chrome_download", "chrome_open_tabs", "gimp_export_jpeg", "gimp_resize_crop", "gimp_transform",
    "multi_download_extract", "multi_web_to_csv", "vscode_fix_function", "vscode_rename_symbol", "vscode_setting",
})
MAX_TASKS_PER_RUN = 2000
SELECTOR = re.compile(r"^([a-z0-9_]+)(?::(\d+)(?:-(\d+))?)?$")
FACTORY_KEY = re.compile(r"^t6-[a-z0-9-]+-(\d{4,})$")

ENVIRONMENT = {
    "name": "drums-desktop",
    "kind": "desktop",
    "backend": "drumsd",
    # Stored as given; this call builds nothing. It names what the tasks assume: the Drums desktop image, tasks in
    # OSWorld's JSON format, the screen size the tasks were written for.
    "recipe": {"image": "osworld-ubuntu", "task_format": "osworld", "screen": {"width": 1920, "height": 1080}},
    "network": {"mode": "off"},
}


def parse_selector(text):
    """"files_zip" -> ("files_zip", [0]); "files_zip:3" -> [3]; "files_zip:0-7" -> [0..7]."""
    m = SELECTOR.match(text)
    if not m:
        raise ValueError(f"--task {text!r}: expected FAMILY, FAMILY:INDEX or FAMILY:FIRST-LAST")
    family, first, last = m.group(1), int(m.group(2) or 0), m.group(3)
    last = first if last is None else int(last)
    if last < first:
        raise ValueError(f"--task {text!r}: the range ends before it starts")
    return family, list(range(first, last + 1))


def merge_selections(selectors):
    """-> {family: sorted unique indices}, families in the order first named."""
    out = {}
    for text in selectors:
        family, indices = parse_selector(text)
        out.setdefault(family, set()).update(indices)
    return {f: sorted(i) for f, i in out.items()}


def runs(indices):
    """Sorted indices -> [(first, count)] of consecutive runs, the form the factory generates in."""
    out = []
    for i in indices:
        if out and out[-1][0] + out[-1][1] == i:
            out[-1] = (out[-1][0], out[-1][1] + 1)
        else:
            out.append((i, 1))
    return out


def check_families(selections, known, allow_parked=False):
    unknown = [f for f in selections if f not in known]
    if unknown:
        raise ValueError(f"unknown family {', '.join(unknown)}; --list-families shows the {len(known)} there are")
    parked = [f for f in selections if f in PARKED_FAMILIES]
    if parked and not allow_parked:
        raise ValueError(f"{', '.join(parked)}: parked by the factory's audit (the app is not proven on Drums desktops); --allow-parked overrides")


def index_of_key(key):
    m = FACTORY_KEY.match(key)
    return int(m.group(1)) if m else None


def task_from_record(desktop_task, solution, seed, split):
    """One factory record -> the task the API takes. Nothing of `solution` but its family is used: the oracle, the
    near misses and the parameters stay local. The title carries no part of the instruction, because a held-out
    task's title and key stay readable after its content is sealed."""
    index = index_of_key(desktop_task["id"])
    return {
        "key": desktop_task["id"],
        "title": f"{solution['family']} {index:04d}" if index is not None else desktop_task["id"],
        "split": split,
        "family": solution["family"],
        "seed": seed,
        "body": {"instruction": desktop_task["instruction"], "setup": {"osworld_task": desktop_task}, "expected": {}},
    }


def verifier_definition(commit, generator_version, verifier_sha256):
    return {
        "name": "drums-t6",
        "kind": "state_check",
        # Stored as given: it records which checker the tasks name. The checker itself runs on the Drums desktop host.
        "spec": {
            "verifier": VERIFIER_NAME,
            "verifier_sha256": verifier_sha256,
            "generator_version": generator_version,
            "functions": {"primary": "check", "redundant": "check_alt"},
            "source": {"repo": VERIFIERS_REPO, "commit": commit, "path": VERIFIER_PATH, "licence": VERIFIERS_LICENCE},
        },
    }


def build_plan(records, seed, split, commit, generator_version, verifier_sha256):
    return {
        "environment": ENVIRONMENT,
        "verifier": verifier_definition(commit, generator_version, verifier_sha256),
        "tasks": [task_from_record(t, s, seed, split) for t, s in records],
    }


def other_side(existing, planned_keys, split):
    """The project's factory tasks on the other side of the held-out line from `split`, without the planned keys.
    Only rows this recipe could have made (a factory key, a family, a seed) are returned."""
    sealed_side = split == "held_out"
    return [
        r for r in existing
        if (r["split"] == "held_out") != sealed_side and r["key"] not in planned_keys
        and index_of_key(r["key"]) is not None and r.get("family") and r.get("seed") is not None
    ]


def held_out_problems(existing, planned, seed, split, regenerate, overlaps):
    """Why this upload would break the held-out line, as a list of sentences (empty: it does not).

    `planned`: [(desktop_task, solution)]. `regenerate(family, seed, index)` -> (desktop_task, solution).
    `overlaps(train, heldout)` is the factory's own check (drums_tasks.split.overlaps): same instruction, a seeded
    file with the same path and content, or the same parameters."""
    others = other_side(existing, {t["id"] for t, _ in planned}, split)
    problems = []
    same_seed = sorted(r["key"] for r in others if r["seed"] == seed)
    if same_seed:
        side = "train or validation" if split == "held_out" else "held-out"
        problems.append(f"seed {seed} is already used by {len(same_seed)} {side} task(s) of this project ({', '.join(same_seed[:5])}{', ...' if len(same_seed) > 5 else ''}); "
                        "held-out tasks must come from another seed")
    rebuilt = []
    for r in others:
        t, s = regenerate(r["family"], r["seed"], index_of_key(r["key"]))
        if task_body_sha256({"instruction": t["instruction"], "setup": {"osworld_task": t}, "expected": {}}) != r.get("body_sha256"):
            problems.append(f"{r['key']} is in the project with content this generator does not rebuild from seed {r['seed']}; it cannot be checked for overlap")
            continue
        rebuilt.append((t, s))
    train, heldout = (rebuilt, planned) if split == "held_out" else (planned, rebuilt)
    for c in overlaps(train, heldout):
        problems.append(f"held-out {c['heldout']} overlaps {c['train']} ({c['kind']}{': ' + c['path'] if c.get('path') else ''})")
    return problems


def check_pin(source, allow_unpinned=False, git=None):
    """The checkout's commit; refuses one that is not the pinned commit with an unchanged factory."""
    def default_git(*args):
        r = subprocess.run(["git", "-C", source, *args], capture_output=True, text=True)
        if r.returncode != 0:
            raise ValueError(f"{source}: not a git checkout of drums-verifiers ({r.stderr.strip()[:200]})")
        return r.stdout.strip()

    git = git or default_git
    commit = git("rev-parse", "HEAD")
    changed = bool(git("status", "--porcelain", "--", "src/drums_tasks"))
    if (commit != VERIFIERS_COMMIT or changed) and not allow_unpinned:
        what = "has local changes under src/drums_tasks" if commit == VERIFIERS_COMMIT else f"is at {commit[:12]}"
        raise ValueError(f"{source} {what}; this recipe is pinned to {VERIFIERS_COMMIT}. Check that commit out, or pass --allow-unpinned and record what you used.")
    return commit + ("+local-changes" if changed else "")


def load_factory(source):
    """Import the factory from the checkout. -> (build module, split module, generator version, verifier sha256)."""
    src = os.path.join(source, "src")
    if not os.path.isfile(os.path.join(src, "drums_tasks", "build.py")):
        raise ValueError(f"{source}: no src/drums_tasks/build.py; point --source at a drums-verifiers checkout")
    sys.path.insert(0, src)
    import drums_tasks
    from drums_tasks import build, split

    with open(os.path.join(source, VERIFIER_PATH), "rb") as f:
        verifier_sha256 = hashlib.sha256(f.read()).hexdigest()
    return build, split, drums_tasks.GENERATOR_VERSION, verifier_sha256


def generate(build, seed, selections):
    """-> [(desktop_task, solution)] for {family: indices}, in the order given."""
    out = []
    for family, indices in selections.items():
        for first, count in runs(indices):
            tasks, solutions = build.generate(seed, only={family}, count=count, start=first)
            out += list(zip(tasks, solutions))
    return out


def source_from(args):
    source = args.source or os.environ.get("DRUMS_VERIFIERS_DIR", "")
    if not source:
        raise ValueError("pass --source or set DRUMS_VERIFIERS_DIR to a drums-verifiers checkout (see the README)")
    return os.path.abspath(os.path.expanduser(source))


def list_families(argv):
    ap = argparse.ArgumentParser(description="List the factory's task families.")
    ap.add_argument("--list-families", action="store_true")
    ap.add_argument("--source")
    ap.add_argument("--allow-unpinned", action="store_true")
    args = ap.parse_args(argv)

    def body():
        source = source_from(args)
        commit = check_pin(source, args.allow_unpinned)
        build, _, generator_version, _ = load_factory(source)
        print(f"drums-verifiers {commit}  generator {generator_version}  {len(build.ALL)} families (variants at scale 1)")
        for family in sorted(build.ALL):
            print(f"  {family:<28} {build.ALL[family][1]:>4}{'  parked' if family in PARKED_FAMILIES else ''}")
        return None

    return run(body)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--list-families" in argv:
        return list_families(argv)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_connection_arguments(ap)
    ap.add_argument("--task", action="append", required=True, metavar="FAMILY[:INDEX|:FIRST-LAST]", help="variants to build and upload (repeatable)")
    ap.add_argument("--split", choices=SPLITS, default="train", help="the split the selected tasks go into (default train)")
    ap.add_argument("--seed", type=int, required=True, help="the seed the tasks are built from")
    ap.add_argument("--source", help="the drums-verifiers checkout (default: DRUMS_VERIFIERS_DIR)")
    ap.add_argument("--allow-unpinned", action="store_true", help="accept a checkout that is not the pinned commit; the commit used is recorded in the verifier")
    ap.add_argument("--allow-parked", action="store_true", help="accept families the factory's audit parks")
    args = ap.parse_args(argv)

    def body():
        if not 0 <= args.seed <= 2**53 - 1:
            raise ValueError("--seed must be a whole number from 0 to 9007199254740991")
        selections = merge_selections(args.task)
        total = sum(len(i) for i in selections.values())
        if total > MAX_TASKS_PER_RUN:
            raise ValueError(f"{total} tasks selected; at most {MAX_TASKS_PER_RUN} in one run")
        source = source_from(args)
        commit = check_pin(source, args.allow_unpinned)
        build, split_module, generator_version, verifier_sha256 = load_factory(source)
        if not args.allow_unpinned and (generator_version, verifier_sha256) != (GENERATOR_VERSION, VERIFIER_SHA256):
            raise ValueError(f"the checkout's generator ({generator_version}) or verifier ({verifier_sha256[:12]}) is not the pinned one")
        check_families(selections, build.ALL, args.allow_parked)
        records = generate(build, args.seed, selections)
        print(f"{'source':<12} drums-verifiers {commit[:12]}{commit[40:]}  generator {generator_version}  verifier {VERIFIER_NAME} {verifier_sha256[:12]}  seed {args.seed}  {len(records)} task(s)")
        plan = build_plan(records, args.seed, args.split, commit, generator_version, verifier_sha256)
        api = api_from_arguments(args)

        def regenerate(family, seed, index):
            if family not in build.ALL:
                raise ValueError(f"the project has a task of family {family!r}, which this checkout does not have")
            return generate(build, seed, {family: [index]})[0]

        problems = held_out_problems(api.tasks(), records, args.seed, args.split, regenerate, split_module.overlaps)
        if problems:
            raise ValueError("nothing was sent, the held-out line would break:\n  " + "\n  ".join(problems))
        return ingest(api, plan, dry_run=args.dry_run)

    return run(body)


if __name__ == "__main__":
    sys.exit(main())
