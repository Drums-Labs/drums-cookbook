"""The task-factory recipe: selectors, what is uploaded, the pin, and the held-out line."""
import json
import os

import pytest

from conftest import FakeProject, verifiers_checkout


def record(family="files_zip", index=0, instruction="Zip the folder.", params=None):
    task_id = f"t6-{family.replace('_', '-')}-{index:04d}"
    task = {"id": task_id, "snapshot": "files", "instruction": instruction, "source": "drums-t6-factory", "config": [],
            "related_apps": ["files"], "evaluator": {"func": "drums_verifier", "verifier": "drums_t6", "function": "check", "options": {"kind": "files_state"}}}
    solution = {"id": task_id, "family": family, "app": "files", "seed": 1, "params": params or {"n": index},
                "oracle": [{"type": "execute", "command": ["SECRET-ORACLE"]}], "near_misses": [], "scope_probe": []}
    return task, solution


def test_selectors(factory):
    assert factory.parse_selector("files_zip") == ("files_zip", [0])
    assert factory.parse_selector("files_zip:3") == ("files_zip", [3])
    assert factory.parse_selector("d1_files_collect:8-11") == ("d1_files_collect", [8, 9, 10, 11])
    for bad in ("Files", "files_zip:", "files_zip:3-1", "files_zip:a", "files zip", ""):
        with pytest.raises(ValueError):
            factory.parse_selector(bad)
    assert factory.merge_selections(["b:2-3", "a", "b:3-5", "b:9"]) == {"b": [2, 3, 4, 5, 9], "a": [0]}
    assert factory.runs([2, 3, 4, 5, 9]) == [(2, 4), (9, 1)]
    assert factory.runs([]) == []


def test_unknown_and_parked_families_are_refused(factory):
    known = {"files_zip": None, "chrome_download": None}
    factory.check_families({"files_zip": [0]}, known)
    with pytest.raises(ValueError, match="unknown family"):
        factory.check_families({"nope": [0]}, known)
    with pytest.raises(ValueError, match="parked"):
        factory.check_families({"chrome_download": [0]}, known)
    factory.check_families({"chrome_download": [0]}, known, allow_parked=True)


def test_a_task_carries_the_desktop_task_and_nothing_of_the_solution(factory):
    task, solution = record(index=7, instruction="Zip ~/Documents/reports into reports.zip.")
    made = factory.task_from_record(task, solution, seed=42, split="held_out")
    assert made["key"] == "t6-files-zip-0007" and made["title"] == "files_zip 0007"
    assert (made["split"], made["family"], made["seed"]) == ("held_out", "files_zip", 42)
    assert made["body"] == {"instruction": task["instruction"], "setup": {"osworld_task": task}, "expected": {}}
    sent = json.dumps(made)
    assert "SECRET-ORACLE" not in sent and "near_misses" not in sent and "params" not in sent
    assert "Zip" not in made["title"] and "Zip" not in made["key"]


def test_the_plan_names_the_checker_and_where_it_came_from(factory):
    plan = factory.build_plan([record()], 1, "train", factory.VERIFIERS_COMMIT, factory.GENERATOR_VERSION, factory.VERIFIER_SHA256)
    assert plan["environment"]["name"] == "drums-desktop" and plan["environment"]["network"] == {"mode": "off"}
    spec = plan["verifier"]["spec"]
    assert spec["verifier"] == "drums_t6" and spec["verifier_sha256"] == factory.VERIFIER_SHA256
    assert spec["source"] == {"repo": factory.VERIFIERS_REPO, "commit": factory.VERIFIERS_COMMIT, "path": factory.VERIFIER_PATH, "licence": "Apache-2.0"}


def test_the_pin(factory):
    def git_at(commit, status=""):
        return lambda *args: commit if args[0] == "rev-parse" else status
    assert factory.check_pin("x", git=git_at(factory.VERIFIERS_COMMIT)) == factory.VERIFIERS_COMMIT
    with pytest.raises(ValueError, match="pinned"):
        factory.check_pin("x", git=git_at("a" * 40))
    with pytest.raises(ValueError, match="local changes"):
        factory.check_pin("x", git=git_at(factory.VERIFIERS_COMMIT, " M src/drums_tasks/core.py"))
    assert factory.check_pin("x", allow_unpinned=True, git=git_at("a" * 40)) == "a" * 40
    assert factory.check_pin("x", allow_unpinned=True, git=git_at("a" * 40, " M f")).endswith("+local-changes")


def row(factory, task, split, seed, family="files_zip"):
    body = {"instruction": task["instruction"], "setup": {"osworld_task": task}, "expected": {}}
    return {"id": "id-" + task["id"], "key": task["id"], "split": split, "family": family, "seed": seed, "body_sha256": factory.task_body_sha256(body)}


def by_instruction(train, heldout):
    seen = {t["instruction"]: t["id"] for t, _ in train}
    return [{"heldout": t["id"], "train": seen[t["instruction"]], "kind": "instruction"} for t, _ in heldout if t["instruction"] in seen]


def test_the_held_out_line(factory):
    train = [record(index=i, instruction=f"train {i}") for i in range(3)]
    store = {(s["family"], 1, factory.index_of_key(t["id"])): (t, s) for t, s in train}
    regenerate = lambda family, seed, index: store[(family, seed, index)]
    existing = [row(factory, t, "train", 1) for t, _ in train] + [{"id": "x", "key": "my-own-task", "split": "train", "family": None, "seed": None, "body_sha256": "0" * 64}]

    clean = [record(index=8, instruction="held 8")]
    assert factory.held_out_problems(existing, clean, 2, "held_out", regenerate, by_instruction) == []
    # the same seed on both sides
    assert "seed 1 is already used" in factory.held_out_problems(existing, clean, 1, "held_out", regenerate, by_instruction)[0]
    # the same instruction on both sides, found by the factory's check
    clash = [record(index=9, instruction="train 1")]
    assert factory.held_out_problems(existing, clash, 2, "held_out", regenerate, by_instruction) == ["held-out t6-files-zip-0009 overlaps t6-files-zip-0001 (instruction)"]
    # more train tasks never need the check against other train tasks
    assert factory.held_out_problems(existing, clash, 1, "train", regenerate, by_instruction) == []
    # a train upload is checked against the held-out tasks already there
    held = [record(index=20, instruction="held 20")]
    store[("files_zip", 2, 20)] = held[0]
    sealed = [row(factory, held[0][0], "held_out", 2)]
    assert factory.held_out_problems(sealed, [record(index=30, instruction="held 20")], 3, "train", regenerate, by_instruction) == ["held-out t6-files-zip-0020 overlaps t6-files-zip-0030 (instruction)"]
    # a re-run of the same keys is not compared with itself
    assert factory.held_out_problems(existing, train, 1, "held_out", regenerate, by_instruction) == []
    # a stored task this generator does not rebuild cannot be vouched for
    stale = [{**existing[0], "body_sha256": "0" * 64}]
    assert "cannot be checked" in factory.held_out_problems(stale, clean, 2, "held_out", regenerate, by_instruction)[0]


# ---- with the real factory (needs a drums-verifiers checkout and the factory's pinned packages) -------------------

@pytest.fixture(scope="module")
def real(factory):
    checkout = verifiers_checkout()
    if checkout is None:
        pytest.skip("no drums-verifiers checkout (set DRUMS_VERIFIERS_DIR)")
    pytest.importorskip("openpyxl")
    pytest.importorskip("docx")
    pytest.importorskip("pptx")
    try:
        factory.check_pin(checkout)
    except ValueError as e:
        pytest.skip(str(e))
    return factory.load_factory(checkout)


def test_the_pinned_checkout_is_what_the_recipe_says(factory, real):
    build, _, generator_version, verifier_sha256 = real
    assert generator_version == factory.GENERATOR_VERSION and verifier_sha256 == factory.VERIFIER_SHA256
    assert factory.PARKED_FAMILIES <= set(build.ALL)


def test_real_tasks_build_the_same_twice_fit_the_api_and_keep_the_held_out_line(factory, real):
    build, split_module, generator_version, verifier_sha256 = real
    selections = factory.merge_selections(["files_move_ext:0-2", "calc_new_column:1", "writer_replace:0"])
    records = factory.generate(build, 611, selections)
    assert [t["id"] for t, _ in records] == ["t6-files-move-ext-0000", "t6-files-move-ext-0001", "t6-files-move-ext-0002", "t6-calc-new-column-0001", "t6-writer-replace-0000"]
    assert factory.canonical_json([t for t, _ in records]) == factory.canonical_json([t for t, _ in factory.generate(build, 611, selections)])
    plan = factory.build_plan(records, 611, "train", factory.VERIFIERS_COMMIT, generator_version, verifier_sha256)
    assert all(factory.task_problem(t) is None for t in plan["tasks"])
    assert all(t["body"]["setup"]["osworld_task"]["evaluator"]["verifier"] == "drums_t6" for t in plan["tasks"])

    fake = FakeProject(factory.task_body_sha256)
    api = factory.ProjectApi("http://localhost:3000", "ws", "demo", "test-key", transport=fake.transport)
    assert factory.ingest(api, plan, out=lambda s: None)["created"] == 5
    fake.calls.clear()
    assert factory.ingest(api, plan, out=lambda s: None)["unchanged"] == 5 and fake.writes() == []

    regenerate = lambda family, seed, index: factory.generate(build, seed, {family: [index]})[0]
    existing = api.tasks()
    held = factory.generate(build, 612, {"files_move_ext": [3, 4]})
    assert factory.held_out_problems(existing, held, 612, "held_out", regenerate, split_module.overlaps) == []
    # the same variants under the same seed are the same tasks under other keys: refused twice over
    same = factory.generate(build, 611, {"files_move_ext": [0]})
    same[0][0]["id"] = same[0][1]["id"] = "t6-files-move-ext-0099"
    problems = factory.held_out_problems(existing, same, 611, "held_out", regenerate, split_module.overlaps)
    assert any("seed 611" in p for p in problems) and any("(instruction)" in p for p in problems)


def test_every_family_fits_the_task_size_limit_at_index_0(factory, real):
    build = real[0]
    for family in sorted(build.ALL):
        task, solution = factory.generate(build, 20261207, {family: [0]})[0]
        assert factory.task_problem(factory.task_from_record(task, solution, 20261207, "train")) is None, family
