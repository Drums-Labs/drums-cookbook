"""The custom-desktop-task recipe: its task file, and its tasks scored offline by the verifier they name."""
import importlib.util
import json
import os
import subprocess
import sys

import pytest

from conftest import ROOT, FakeProject, verifiers_checkout

TASK_FILE = os.path.join(ROOT, "examples", "custom-desktop-task", "tasks.json")
HOME = "/home/user"

# The reference end state of each task, as files to write and files to remove. It lives here, not in tasks.json:
# a task that is uploaded never carries its solution.
REFERENCE = {
    "shopping-list": ({"Documents/shopping.txt": "milk\nbread\ncoffee\n"}, []),
    "orders-open": ({"Documents/open_count.txt": "3\n"}, []),
    "orders-late": ({"Documents/late_count.txt": "4"}, []),
    "notes-rename": ({"Documents/final_notes.txt": None}, ["Documents/draft_notes.txt"]),  # None: the draft's own bytes
}
# An end state that looks close and must still score 0.
NEAR_MISS = {
    "shopping-list": ({"Documents/shopping.txt": "bread\nmilk\ncoffee\n"}, []),
    "orders-open": ({"Documents/open_count.txt": "2"}, []),
    "orders-late": ({"Documents/late_count.txt": "four"}, []),
    "notes-rename": ({"Documents/final_notes.txt": None}, []),  # copied, the draft is still there
}


@pytest.fixture(scope="module")
def doc(custom):
    return custom.load_task_file(TASK_FILE)


def test_the_task_file_gives_one_environment_one_verifier_and_tasks_in_every_split(custom, doc):
    plan = custom.build_plan(doc)
    assert plan["environment"]["kind"] == "desktop" and plan["environment"]["backend"] == "drumsd"
    assert plan["verifier"]["kind"] == "state_check"
    assert {t["split"] for t in plan["tasks"]} == {"train", "validation", "held_out"}
    assert len({t["key"] for t in plan["tasks"]}) == len(plan["tasks"])
    for t in plan["tasks"]:
        assert custom.task_problem(t) is None
        desktop_task = t["body"]["setup"]["osworld_task"]
        assert t["body"]["instruction"] == desktop_task["instruction"]
        assert desktop_task["evaluator"]["func"] == "drums_verifier"
        # what stays readable after a held-out task is sealed says nothing about what to do
        assert t["title"].lower() not in t["body"]["instruction"].lower()


def test_task_and_split_narrow_the_plan(custom, doc):
    assert [t["key"] for t in custom.build_plan(doc, only_keys=["orders-late"])["tasks"]] == ["orders-late"]
    assert {t["split"] for t in custom.build_plan(doc, only_split="train")["tasks"]} == {"train"}
    assert custom.build_plan(doc, only_keys=["orders-late"], only_split="train")["tasks"] == []
    with pytest.raises(ValueError):
        custom.build_plan(doc, only_keys=["nope"])


def test_a_task_entry_without_its_desktop_task_is_refused(custom):
    with pytest.raises(ValueError):
        custom.task_from_entry({"key": "a", "title": "A", "split": "train"})
    with pytest.raises(ValueError):
        custom.task_from_entry({"key": "a", "title": "A", "split": "train", "osworld_task": {"id": "a", "instruction": "x"}})


def test_the_recipe_runs_twice_against_the_api_stand_in(custom, doc):
    fake = FakeProject(custom.task_body_sha256)
    api = custom.ProjectApi("http://localhost:3000", "ws", "demo", "test-key", transport=fake.transport)
    assert custom.ingest(api, custom.build_plan(doc), out=lambda s: None)["created"] == 4
    fake.calls.clear()
    assert custom.ingest(api, custom.build_plan(doc), out=lambda s: None)["unchanged"] == 4
    assert fake.writes() == []


# ---- offline scoring with the real verifier ---------------------------------------------------------------------

class DesktopFiles:
    """The part of a verifier's `ctx` these tasks use, over a directory standing in for the desktop's /home/user."""

    def __init__(self, home):
        self.home = str(home)

    def local(self, path):
        assert path.startswith(HOME + "/"), path
        return os.path.join(self.home, path[len(HOME) + 1:])

    def read_file(self, path):
        try:
            with open(self.local(path), "rb") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def run(self, command, **kwargs):
        raise AssertionError("these tasks' checks read files only")


def run_setup(desktop_task, files):
    """Run the task's setup steps as a host would, with /home/user mapped to a local directory."""
    for step in desktop_task["config"]:
        assert step["type"] == "execute" and step["parameters"]["shell"] is False
        command = [files.local(a) if a.startswith(HOME + "/") else a for a in step["parameters"]["command"]]
        assert command[0] == "python3"
        subprocess.run([sys.executable, *command[1:]], check=True)


def apply(state, files, before):
    writes, removes = state
    for rel, text in writes.items():
        path = os.path.join(files.home, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(before if text is None else text.encode())
    for rel in removes:
        os.remove(os.path.join(files.home, rel))


@pytest.fixture(scope="module")
def verifier():
    checkout = verifiers_checkout()
    if checkout is None:
        pytest.skip("no drums-verifiers checkout (set DRUMS_VERIFIERS_DIR)")
    spec = importlib.util.spec_from_file_location("drums_t6", os.path.join(checkout, "src", "drums_tasks", "verifier", "drums_t6.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("key", sorted(REFERENCE))
def test_each_task_scores_0_untouched_1_at_its_reference_state_and_0_at_a_near_miss(doc, verifier, tmp_path, key):
    entry = next(e for e in doc["tasks"] if e["key"] == key)
    desktop_task = entry["osworld_task"]
    evaluator = desktop_task["evaluator"]
    assert (evaluator["verifier"], evaluator["function"]) == ("drums_t6", "check")
    score = lambda files: verifier.check(files, **json.loads(json.dumps(evaluator["options"])))["score"]

    for name, state, want in (("reference", REFERENCE[key], 1.0), ("near miss", NEAR_MISS[key], 0.0)):
        files = DesktopFiles(tmp_path / name.replace(" ", "-"))
        os.makedirs(files.home)
        run_setup(desktop_task, files)
        assert score(files) == 0.0, "doing nothing must fail"
        draft = files.read_file(f"{HOME}/Documents/draft_notes.txt")
        apply(state, files, draft)
        assert score(files) == want, name
        assert score(files) == want, "scoring the same end state again gives the same result"


def test_every_task_has_a_reference_state_in_this_test(doc):
    assert sorted(e["key"] for e in doc["tasks"]) == sorted(REFERENCE) == sorted(NEAR_MISS)
