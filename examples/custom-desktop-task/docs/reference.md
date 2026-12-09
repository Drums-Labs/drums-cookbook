# Custom desktop task: reference

The full details behind the [recipe README](../README.md).

The smallest honest template for bringing your own desktop tasks into a Drums project. One file, `tasks.json`, holds
one environment, one verifier and four tasks; `ingest.py` creates whatever of them the project does not have yet. Copy
this folder, replace the tasks with yours, and run it.

## The dataset

Four tasks written for this cookbook. They are not taken from any benchmark.

| key | split | family | what the model is asked to do |
|---|---|---|---|
| `shopping-list` | train | `notes-write` | write a three-line text file |
| `orders-open` | train | `orders-count` | count rows of a seeded CSV with status `open` and write the number to a file |
| `orders-late` | validation | `orders-count` | the same count over another CSV, status `late` |
| `notes-rename` | held_out | `notes-rename` | rename a seeded file without changing its content |

- Source: this repository. There is no upstream and no source commit to pin. Pin this repository's commit instead.
- Licence: Apache-2.0, like the rest of this repository.
- The checker they name is `drums_t6` from [drums-verifiers](https://github.com/Drums-Labs/drums-verifiers) at commit
  `5420474564e3985ab30b50b523abe31b22d54c4c` (Apache-2.0). The tests in this repository score every task with that
  file (see [Checking the tasks offline](#checking-the-tasks-offline)).

They are deliberately small. Four tasks are enough to show every field. They are not enough to train or measure
anything.

## The harness

- **Environment** `notes-desktop`: `kind: desktop`, `backend: drumsd`, `network: {"mode": "off"}`. Its `recipe`
  (`{"image": "osworld-ubuntu", "task_format": "osworld", "screen": {...}}`) is stored as given. Creating an
  environment through the API builds nothing. The recipe records what the tasks assume: a Drums desktop host's
  OSWorld Ubuntu image, tasks in OSWorld's JSON format, and a 1920x1080 screen.
- **Verifier** `documents-state`: `kind: state_check`. Its `spec` is stored as given and says what the checker reads
  and accepts. The checker itself is named inside each task.
- **Tasks**: each task's `body.setup` is `{"osworld_task": {...}}`, a complete task in OSWorld's JSON format. It holds
  `id`, `instruction`, `config` (setup steps the host runs before the episode, here writing the seeded files) and
  `evaluator`. Drums' evaluation service reads
  this shape and also `{"osworld_task_id": "<id>"}`. `body.instruction` is the same text as the desktop task's
  instruction. `body.expected` describes the end state and holds the task's reference solution, `gold_actions`: a list
  of desktop actions that solve the task. The Drums eval worker steps them on a fresh desktop before the task can be
  ready (the score must be 1), so a task without `gold_actions` stays draft. The score comes from the evaluator.
- **Evaluator**: `{"func": "drums_verifier", "verifier": "drums_t6", "function": "check", "options": {...}}` with the
  check kinds `text_file` and `files_state`. These tasks have no `redundant` checker and no `scope` manifest. The task
  factory's tasks have both (see [../../task-factory](../../task-factory/README.md)). Add both if you want a host's reward
  audit to cross-check the score and to check which files the episode changed (drums-verifiers README, "Verifier
  contract").

## Prerequisites

- [uv](https://docs.astral.sh/uv/). The script has no third-party dependencies and declares Python 3.11 or later
  inline (PEP 723), so `uv run ingest.py` is the whole setup. `python3 ingest.py` works too.
- A Drums project. Its slug is in the console URL, `/w/<workspace>/projects/<project>`.
- A workspace API key with the scopes `projects:read` and `projects:write`, in `DRUMS_API_KEY`. The setup prompt on
  the project's Overview page can make one (it expires after 30 days). The workspace's API keys page
  (`/w/<workspace>/api-keys`) also works.
  Never put the key in a file in your repository.

## Ingest

```bash
export DRUMS_API_KEY=...          # projects:read and projects:write
cd examples/custom-desktop-task

uv run ingest.py --workspace <workspace> --project <project> --dry-run    # reads only, prints the plan
uv run ingest.py --workspace <workspace> --project <project>              # creates what is missing
uv run ingest.py --workspace <workspace> --project <project>              # again: everything "unchanged", no write
```

| flag | meaning |
|---|---|
| `--workspace`, `--project` | slugs, as in the console URL |
| `--split train\|validation\|held_out` | only the tasks of that split |
| `--task KEY` | only this task (repeatable) |
| `--file PATH` | another task file in the same format |
| `--base-url URL` | where the console is served. Default `https://console.drums.run`, or `DRUMS_BASE_URL`. Plain `http` is accepted for `localhost` only. |
| `--dry-run` | read the project and print what would be created, send no write |

It prints one line per record and a summary:

```text
project      my-project  status active  environments 0  verifiers 0  train 0  validation 0  held_out 0
environment  notes-desktop v1  created  561c4b81-...
verifier     documents-state v1  created  1b0b5f9c-...
task         shopping-list  train  created  draft  9c7fdb2c-...
task         orders-open  train  created  draft  b41ca091-...
task         orders-late  validation  created  draft  43f70261-...
task         notes-rename  held_out  created  draft  a1c391bc-...
summary      created 4, unchanged 0, conflicts 0, skipped 0
note         Tasks are saved as "draft". ...
```

Exit code 0: done. 1: some task was a conflict or was skipped. 2: stopped before or during the run (the message names
the status, the API's `request_id` and a hint).

### Running it twice

The project API cannot edit or delete anything: posting an environment or verifier name that exists creates its next
version, and a task key can be used once per project. So the script reads before it writes:

- An environment or verifier is reused when its newest version has the same `kind`, `backend`, `recipe` and `network`
  (or the same `kind` and `spec`). Otherwise the next version is created, and the line says `(v1 differs)`.
- A task whose key exists is `unchanged` when its split, its content hash and its environment and verifier versions all
  match. The script computes the same `body_sha256` the API stores (canonical JSON, sha256). Otherwise it is reported
  as a `CONFLICT` and nothing is sent. To change a task, give it a new key.

### Your own tasks

Each entry of `tasks`:

| field | |
|---|---|
| `key` | unique in the project. 1 to 200 characters from letters, digits and `. _ : -` |
| `title` | what the console lists. Keep the instruction out of it: a held-out task's title and key stay readable after its content is sealed. |
| `split` | `train`, `validation` or `held_out`. It cannot be changed later. |
| `family`, `seed` | optional: a group of tasks made from one template, and a whole number |
| `osworld_task` | the desktop task: `id`, `instruction`, `config`, `evaluator` (OSWorld's JSON format) |
| `expected` | a JSON object describing the end state, with `gold_actions`: the desktop actions that solve the task (needed for the task to become ready) |

Limits the script checks before it sends anything: an instruction of at most 20,000 characters, and `setup` and
`expected` of at most 262,144 bytes of JSON each.

A held-out task is sealed when it is saved: `GET .../tasks/<id>` answers `"body": null, "sealed": true` from then on.
Keep your own copy of every held-out task.

## Checking the tasks offline

`tests/test_custom_desktop_task.py` runs each task's setup steps into a temporary directory standing in for
`/home/user`, then scores three end states with the real `drums_t6.check`: untouched (must score 0), a reference end
state (must score 1, twice) and a near miss (must score 0). The reference states and near misses live in the test,
never in `tasks.json`, so they are never uploaded. Do the same for your tasks before you upload them: it is the
check the platform will run before a task becomes ready (below).

```bash
DRUMS_VERIFIERS_DIR=/path/to/drums-verifiers uv run --with pytest pytest tests/test_custom_desktop_task.py
```

## Evaluation

What happens on Drums today, as checked against the console's code and a local console on 2026-12-07:

1. Tasks are saved as `draft`. A task becomes `ready` only after its verifier check passes three ways: the reference
   solution passes, doing nothing fails, and scoring the same end state again gives the same result. **Nothing on the
   platform runs that check yet**, so the tasks stay draft.
2. A task-set version is frozen from ready tasks (`POST .../task-set-versions {"name": ..., "split": ...}`). From a
   fresh project this answers `409 "no ready train task to freeze"`, so **no version can be frozen yet**.
3. An evaluation is opened by a signed-in member in the console, on a frozen version. An API key cannot open one
   (`403`). **No evaluation worker is deployed**, so a report opened today stays `queued`. When one runs, it produces
   a report: attempts per task and seed, valid attempts, successes and a success rate.

Outside the platform, the same task JSONs can run on a Drums desktop host you have access to with drums-verifiers
(`DrumsTaskset` reads a directory of `<id>.json` files through `tasks_dir`). This cookbook has not run that path.

```bash
python3 - <<'EOF'
import json, os
doc = json.load(open("tasks.json"))
os.makedirs("osworld-tasks/train", exist_ok=True)
for entry in doc["tasks"]:
    if entry["split"] == "train":
        task = entry["osworld_task"]
        with open(os.path.join("osworld-tasks/train", task["id"] + ".json"), "w") as f:
            json.dump(task, f, indent=1)
EOF
```

## Training

Not on Drums yet. A training run needs a frozen train version (see above). A run queued in the console is stored as
`queued`, and **no Drums-run trainer is connected**, so it does not start.

You can train on your own GPUs today with drums-verifiers' templates
([docs/train-on-your-gpus.md](https://github.com/Drums-Labs/drums-verifiers/blob/main/docs/train-on-your-gpus.md),
prime-rl GRPO on Modal or an 8-GPU machine), pointing its taskset at the exported directory above. Four tasks are a
template, not a training set.

## Appendix: provenance and what is excluded

- Every task, file name, CSV row and instruction here was written for this cookbook. None comes from a public
  benchmark, so none of them can leak a benchmark into training.
- `notes-rename`'s `files_state` check pins the renamed file's sha256
  (`b49e3cae...`), which is the sha256 of the draft text that its setup writes.
- Not uploaded: the reference end states and near misses (they are in `tests/` only), and anything outside `tasks.json`.
- Uploaded and readable by any workspace member with `projects:read`, for every split: key, title, split, family,
  seed and the content hash. For train and validation tasks also the whole body, including the evaluator and its
  options, which is the expected end state. This is how OSWorld's format works: the host needs the evaluator to score
  the task. In an episode the model is shown only the instruction and the screen.
