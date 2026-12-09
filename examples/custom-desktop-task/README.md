# Custom desktop task

The smallest template for bringing your own desktop tasks into a Drums project. `tasks.json` holds one environment,
one verifier and four tasks, and `ingest.py` creates whichever of them the project doesn't have yet. Copy this
folder, replace the tasks with yours, and run it.

The four tasks were written for this cookbook. They're too few to train on; they're here to show every field.
Field-by-field details: [docs/reference.md](docs/reference.md).

## The harness

- **Environment** `notes-desktop`: a Drums desktop with the OSWorld Ubuntu image, a 1920x1080 screen and no network.
- **Verifier** `documents-state`: the `drums_t6` checker from drums-verifiers.
- **Tasks**: each one is a complete task in OSWorld's JSON format (instruction, setup steps, evaluator), plus
  `gold_actions`, the desktop actions that solve it.

## Prerequisites

- [uv](https://docs.astral.sh/uv/). The script has no third-party dependencies.
- A Drums project, and an API key with `projects:read` and `projects:write` in `DRUMS_API_KEY`. Don't put the key in
  a file in your repo.

## Ingest

```bash
cd examples/custom-desktop-task
uv run ingest.py --workspace <workspace> --project <project> --dry-run   # prints the plan, writes nothing
uv run ingest.py --workspace <workspace> --project <project>
```

Running it again prints `unchanged` and sends nothing. The API can't edit a task, so to change one, give it a new key.
Held-out tasks are sealed once saved, so keep your own copy.

Before you upload your own tasks, check them offline the way `tests/test_custom_desktop_task.py` does: doing nothing
must score 0, the reference end state 1, and a near miss 0.

## Evaluation

Not yet. Tasks are saved as `draft` and become `ready` only once their verifier check passes.
Nothing on the platform runs that check yet, so you can't freeze a task-set version from them.
No evaluation worker is deployed either. Details, and how to run the same tasks on your own Drums host: [docs/reference.md](docs/reference.md#evaluation).

## Training

Not on Drums yet: a run needs a frozen train version, and no Drums-run trainer is connected. You can train on your
own GPUs with
[drums-verifiers](https://github.com/Drums-Labs/drums-verifiers/blob/main/docs/train-on-your-gpus.md).

## Appendix: provenance and what is excluded

Every task and file here was written for this cookbook, so none of it can leak a public benchmark into training. The
reference end states and near misses live in `tests/` and are never uploaded. Workspace members can read the full
body of train and validation tasks, including the expected end state. Licence: Apache-2.0.
