# Drums cookbook

Runnable recipes for getting tasks into a [Drums](https://drums.run) project. Drums trains and evaluates computer-use
models: agents that operate a real Linux desktop. Each recipe is one folder with a README and one script. A person can
follow it by hand, and a coding agent can follow it from a link.

In a Drums project:

- a **task set** is a list of tasks. Each task is one instruction, the **environment** it runs in and the
  **verifier** that decides whether it was done;
- every task belongs to one split: **train**, **validation** or **held-out**. A held-out task's content is sealed
  when it is saved;
- a **task-set version** freezes the ready tasks of one split, so an evaluation always runs on the same tasks;
- an **evaluation** runs a model on a frozen version and produces a **report**.

## Recipes

| Recipe | Tasks | Source and licence | Splits |
|---|---|---|---|
| [custom-desktop-task](examples/custom-desktop-task/) | 4 hand-written desktop tasks in one JSON file: the template for your own | this repository, Apache-2.0 | train, validation, held-out |
| [task-factory](examples/task-factory/) | generated desktop tasks (Calc, Writer, Impress, files, multi-app), with a guard that keeps held-out apart from train | [drums-verifiers](https://github.com/Drums-Labs/drums-verifiers) `5420474`, Apache-2.0 | train, validation, held-out |

Every script takes the same connection flags: `--workspace`, `--project`, `--split`, `--base-url` (default
`https://console.drums.run`) and `--dry-run`. It reads the API key from `DRUMS_API_KEY`. It is safe to run again: it
reads the project first, creates only what is missing, and prints one line per record (`created`, `unchanged` or
`CONFLICT`).

### Why there is no OSWorld recipe yet

The plan was a recipe built on the OSWorld task definitions in drums-verifiers, pinned to a commit. That is not
possible yet:

- drums-verifiers (at `5420474`) ships no OSWorld task definitions. Its taskset fetches OSWorld tasks by id from a
  Drums desktop host, which serves them from its own pinned OSWorld checkout. That pin is not published with
  drums-verifiers, so a recipe cannot say which tasks it uploads at which commit.
- The project API cannot tell whether a host has a given id, or whether it supports that task. A recipe could not
  check what it uploads.

Until the pinned task list is published, the console's setup prompt has an "OSWorld tasks" starting point that names
tasks by id by hand. OSWorld is a public benchmark. Put its tasks in validation or held-out, never in train.

## Use with a coding agent

1. In Drums, open your project's **Overview** and copy the **setup prompt**. It can make an API key with the scopes
   `projects:read` and `projects:write` that expires after 30 days.
2. Paste the prompt into your coding agent.
3. Paste the recipe's link (the console's **View recipe** link, or the folder's URL in this repository).

The setup prompt tells the agent to show you what it plans to upload and wait for your yes before it sends anything,
and to keep the key in `DRUMS_API_KEY`, never in a file. The recipe gives it the exact commands.

By hand: `export DRUMS_API_KEY=...`, then follow the recipe's README. The scripts need only
[uv](https://docs.astral.sh/uv/): each declares its Python version and dependencies inline (PEP 723), so
`uv run ingest.py ...` is the whole setup.

## What works on Drums today

Checked against the console's code and a local console on 2026-12-07:

| Step | Today |
|---|---|
| Create environments, verifiers and tasks with an API key | works. Both recipes were run against a local console, twice each. |
| A task becomes `ready` | **not yet.** A task needs its verifier check to pass, and nothing on the platform runs that check yet. Tasks stay `draft`. |
| Freeze a task-set version | **not from a fresh project.** It needs ready tasks; the API answers `409`. |
| Run an evaluation | **not yet.** A signed-in member opens it in the console (an API key gets `403`), and no evaluation worker is deployed, so a report stays `queued`. |
| Train on Drums | **not yet.** A run is stored `queued` and no Drums-run trainer is connected. |
| Train on your own GPUs | possible with drums-verifiers' templates ([train-on-your-gpus](https://github.com/Drums-Labs/drums-verifiers/blob/main/docs/train-on-your-gpus.md)). Not run by this cookbook. |

Each recipe's README repeats what this means for its tasks.

## Layout

```text
README.md
LICENSE                         Apache-2.0
examples/
  <recipe>/
    README.md                   the dataset, its source commit and licence, the harness, prerequisites, ingest
                                commands, evaluation, training, provenance and what is excluded
    ingest.py                   one self-contained script (PEP 723 header)
    ...                         the recipe's data, when it has its own
tests/                          pytest for everything that runs without a server
```

The scripts share one API client, copied into each so that every script stays a single file. A test checks that the
copies are identical. The Drums Python SDK has no project calls yet, so the client talks to the project HTTP API
(`/api/w/<workspace>/projects/<project>/...`) with the standard library.

## Tests

```bash
uv run --no-project --python 3.12 --with pytest \
  --with openpyxl==3.1.5 --with python-docx==1.2.0 --with python-pptx==1.0.2 --with pillow==11.0.0 --with lxml==6.1.3 \
  python -m pytest
```

The tests need no server. They use an in-memory stand-in for the project API, built from the console's route handlers.
With a drums-verifiers checkout at the pinned commit (`DRUMS_VERIFIERS_DIR`, or a sibling folder named
`drums-verifiers`), they also score the custom tasks with the real checker and build real factory tasks. Without one,
those tests are skipped.

## Adding a recipe

A recipe is a folder under `examples/` with a `README.md` and an `ingest.py`. The script starts with the PEP 723 header
and carries the shared client block unchanged. Its README covers: what the dataset is (source commit and licence), the
harness, prerequisites, the exact ingest commands, how to run an evaluation, whether training is possible, and an
appendix on provenance and what is excluded. Add a row to the table above. Pin every external source to a commit.

## Licence

This repository is licensed under the Apache License 2.0, see [LICENSE](LICENSE). Datasets and code that a recipe
downloads or generates keep their own licences, named in each recipe's README. Using a recipe does not relicense them.
