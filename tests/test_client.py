"""The shared client: hashing that matches the API, and an ingest that can be run twice."""
import hashlib
import json

import pytest

from conftest import FakeProject

# JSON.stringify of each number in Node 22, which is what the API hashes.
JS_NUMBERS = [
    (0.1, "0.1"), (1.0, "1"), (-0.0, "0"), (1e21, "1e+21"), (1e22, "1e+22"), (1.5e-7, "1.5e-7"), (0.000001, "0.000001"),
    (0.00001, "0.00001"), (123456789012345680000.0, "123456789012345680000"), (1e-7, "1e-7"), (100.0, "100"), (2.5, "2.5"),
    (-3.25e-9, "-3.25e-9"), (5e-324, "5e-324"), (1.7976931348623157e308, "1.7976931348623157e+308"),
    (0.30000000000000004, "0.30000000000000004"), (1234.5678, "1234.5678"), (1e20, "100000000000000000000"), (7, "7"), (-12, "-12"),
]


@pytest.mark.parametrize("value,text", JS_NUMBERS)
def test_numbers_are_written_as_javascript_writes_them(custom, value, text):
    assert custom.canonical_json(value) == text


def test_canonical_json_sorts_keys_escapes_non_ascii_and_drops_whitespace(custom):
    assert custom.canonical_json({"b": [1, True, None, "x"], "a": {"d": 2, "c": "é"}}) == '{"a":{"c":"\\u00e9","d":2},"b":[1,true,null,"x"]}'
    # an astral character sorts by its UTF-16 code units (d83d...), before U+FB01
    assert custom.canonical_json({"ﬁ": 1, "\U0001f600": 2}) == '{"\\ud83d\\ude00":2,"\\ufb01":1}'
    assert custom.canonical_json("a \t\"/\x7f") == '"a\\u2028\\t\\"/\x7f"'


def test_canonical_json_refuses_what_has_no_single_form(custom):
    for bad in (float("nan"), float("inf"), 2**53, {1: "a"}, {"a": object()}):
        with pytest.raises(ValueError):
            custom.canonical_json(bad)


def test_task_body_hash_trims_the_instruction_and_defaults_setup_and_expected(custom):
    want = hashlib.sha256(b'{"expected":{},"instruction":"Do it","setup":{}}').hexdigest()
    assert custom.task_body_sha256({"instruction": "  Do it\n﻿"}) == want
    assert custom.task_body_sha256({"instruction": "Do it", "setup": {}, "expected": {}}) == want


def test_plain_http_is_refused_except_for_this_machine(custom):
    assert custom.check_base_url("http://localhost:3000/") == "http://localhost:3000"
    assert custom.check_base_url("https://console.drums.run") == "https://console.drums.run"
    for bad in ("http://console.drums.run", "ftp://x", "console.drums.run"):
        with pytest.raises(ValueError):
            custom.check_base_url(bad)


def test_task_problem_names_what_the_api_would_refuse(custom):
    ok = {"key": "a-1", "title": "A", "split": "train", "body": {"instruction": "x", "setup": {}, "expected": {}}}
    assert custom.task_problem(ok) is None
    assert "key" in custom.task_problem({**ok, "key": "has space"})
    assert "split" in custom.task_problem({**ok, "split": "test"})
    assert "instruction" in custom.task_problem({**ok, "body": {"instruction": "   "}})
    assert "setup is" in custom.task_problem({**ok, "body": {"instruction": "x", "setup": {"blob": "a" * 262_144}}})


def test_classify_task(custom):
    task = {"key": "k", "split": "train", "body": {"instruction": "x", "setup": {"a": 1}, "expected": {}}}
    row = {"id": "t1", "split": "train", "body_sha256": custom.task_body_sha256(task["body"]), "environment_id": "e1", "verifier_id": "v1"}
    assert custom.classify_task(None, task, "e1", "v1")[0] == "create"
    assert custom.classify_task(row, task, "e1", "v1")[0] == "unchanged"
    assert custom.classify_task(row, task, None, None)[0] == "unchanged"
    assert "split" in custom.classify_task({**row, "split": "held_out"}, task, "e1", "v1")[1]
    assert "different content" in custom.classify_task({**row, "body_sha256": "0" * 64}, task, "e1", "v1")[1]
    assert "bound to another" in custom.classify_task(row, task, "e2", "v1")[1]


def test_latest_named_ignores_retired_and_other_names(custom):
    rows = [{"name": "a", "version": 1, "status": "draft"}, {"name": "a", "version": 2, "status": "retired"}, {"name": "b", "version": 9, "status": "draft"}]
    assert custom.latest_named(rows, "a")["version"] == 1
    assert custom.latest_named(rows, "c") is None


def plan(n=3):
    return {
        "environment": {"name": "env", "kind": "desktop", "backend": "drumsd", "recipe": {"image": "x"}, "network": {"mode": "off"}},
        "verifier": {"name": "ver", "kind": "state_check", "spec": {"reads": "files"}},
        "tasks": [{"key": f"t-{i}", "title": f"T {i}", "split": "held_out" if i == 0 else "train", "family": "f", "seed": None,
                   "body": {"instruction": f"do {i}", "setup": {"n": i, "tol": 0.01}, "expected": {}}} for i in range(n)],
    }


def api_for(custom, fake):
    return custom.ProjectApi("http://localhost:3000", "ws", "demo", "test-key", transport=fake.transport, sleep=lambda s: None)


def test_ingest_creates_everything_once_and_a_second_run_sends_no_write(custom):
    fake = FakeProject(custom.task_body_sha256)
    lines = []
    counts = custom.ingest(api_for(custom, fake), plan(), out=lines.append)
    assert counts == {"created": 3, "unchanged": 0, "conflict": 0, "skipped": 0}
    assert (len(fake.environments), len(fake.verifiers), len(fake.tasks)) == (1, 1, 3)
    assert all(t["environment_id"] == fake.environments[0]["id"] and t["verifier_id"] == fake.verifiers[0]["id"] for t in fake.tasks)
    assert "seed" not in json.dumps(fake.tasks[0]) or fake.tasks[0]["seed"] is None  # a None field is not sent
    assert any("draft" in line and line.startswith("note") for line in lines)

    fake.calls.clear()
    counts = custom.ingest(api_for(custom, fake), plan(), out=lines.append)
    assert counts == {"created": 0, "unchanged": 3, "conflict": 0, "skipped": 0}
    assert fake.writes() == []
    assert (len(fake.environments), len(fake.verifiers), len(fake.tasks)) == (1, 1, 3)


def test_a_dry_run_sends_no_write(custom):
    fake = FakeProject(custom.task_body_sha256)
    counts = custom.ingest(api_for(custom, fake), plan(), dry_run=True, out=lambda s: None)
    assert counts["created"] == 3 and fake.writes() == []


def test_a_changed_environment_gets_a_new_version_and_old_tasks_are_reported_not_duplicated(custom):
    fake = FakeProject(custom.task_body_sha256)
    custom.ingest(api_for(custom, fake), plan(), out=lambda s: None)
    changed = plan()
    changed["environment"]["recipe"] = {"image": "y"}
    lines = []
    counts = custom.ingest(api_for(custom, fake), changed, out=lines.append)
    assert [e["version"] for e in fake.environments] == [1, 2]
    assert counts == {"created": 0, "unchanged": 0, "conflict": 3, "skipped": 0} and len(fake.tasks) == 3
    assert any("v1 differs" in line for line in lines)


def test_a_task_with_other_content_under_the_same_key_is_a_conflict(custom):
    fake = FakeProject(custom.task_body_sha256)
    custom.ingest(api_for(custom, fake), plan(), out=lambda s: None)
    changed = plan()
    changed["tasks"][1]["body"]["instruction"] = "something else"
    counts = custom.ingest(api_for(custom, fake), changed, out=lambda s: None)
    assert counts == {"created": 0, "unchanged": 2, "conflict": 1, "skipped": 0} and len(fake.tasks) == 3


def test_a_stored_hash_that_differs_from_the_local_one_is_reported(custom):
    fake = FakeProject(lambda body: "f" * 64)
    lines = []
    counts = custom.ingest(api_for(custom, fake), plan(1), out=lines.append)
    assert counts["conflict"] == 1 and any("content hash differs" in line for line in lines)


def test_reads_are_retried_and_writes_are_not(custom):
    fake = FakeProject(custom.task_body_sha256)
    fake.fail_next_get = 2
    assert api_for(custom, fake).project()["project"]["slug"] == "demo"
    assert len(fake.calls) == 3

    def down(method, url, headers, data):
        down.n += 1
        return 503, b""
    down.n = 0
    api = custom.ProjectApi("http://localhost:3000", "ws", "demo", "k", transport=down, sleep=lambda s: None)
    with pytest.raises(custom.ApiError) as e:
        api.call("POST", "/tasks", {})
    assert e.value.status == 503 and down.n == 1


def test_an_api_error_carries_code_request_id_and_details(custom):
    fake = FakeProject(custom.task_body_sha256)
    with pytest.raises(custom.ApiError) as e:
        api_for(custom, fake).call("GET", "/nope")
    assert (e.value.status, e.value.code, e.value.request_id) == (404, "not_found", "req_2")
    assert "req_2" in str(e.value)


def test_an_archived_project_or_a_repeated_key_stops_before_any_write(custom):
    fake = FakeProject(custom.task_body_sha256)
    fake.status = "archived"
    with pytest.raises(ValueError):
        custom.ingest(api_for(custom, fake), plan(), out=lambda s: None)
    twice = plan()
    twice["tasks"].append(dict(twice["tasks"][0]))
    with pytest.raises(ValueError):
        custom.ingest(api_for(custom, FakeProject(custom.task_body_sha256)), twice, out=lambda s: None)
    assert fake.writes() == []


def test_run_maps_outcomes_to_exit_codes(custom, capsys):
    assert custom.run(lambda: {"created": 1, "unchanged": 0, "conflict": 0, "skipped": 0}) == 0
    assert custom.run(lambda: {"created": 0, "unchanged": 0, "conflict": 1, "skipped": 0}) == 1
    assert custom.run(lambda: {"created": 0, "unchanged": 0, "conflict": 0, "skipped": 1}) == 1

    def refused():
        raise custom.ApiError(403, "no scope", "forbidden", "req_9", {"scope": "projects:write"}, "POST", "/tasks")
    assert custom.run(refused) == 2
    err = capsys.readouterr().err
    assert "req_9" in err and "projects:write" in err


def test_the_key_comes_from_the_environment_only(custom, monkeypatch):
    class Args:
        base_url, workspace, project = "http://localhost:3000", "ws", "demo"
    monkeypatch.delenv("DRUMS_API_KEY", raising=False)
    with pytest.raises(ValueError):
        custom.api_from_arguments(Args)
    monkeypatch.setenv("DRUMS_API_KEY", "k")
    assert custom.api_from_arguments(Args).root == "http://localhost:3000/api/w/ws/projects/demo"
