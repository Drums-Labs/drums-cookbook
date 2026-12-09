# What works on Drums today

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

## Why there is no OSWorld recipe yet

The plan was a recipe built on the OSWorld task definitions in drums-verifiers, pinned to a commit. That is not
possible yet:

- drums-verifiers (at `5420474`) ships no OSWorld task definitions. Its taskset fetches OSWorld tasks by id from a
  Drums desktop host, which serves them from its own pinned OSWorld checkout. That pin is not published with
  drums-verifiers, so a recipe cannot say which tasks it uploads at which commit.
- The project API cannot tell whether a host has a given id, or whether it supports that task. A recipe could not
  check what it uploads.

Until the pinned task list is published, the console's setup prompt has an "OSWorld tasks" starting point that names
tasks by id by hand. OSWorld is a public benchmark. Put its tasks in validation or held-out, never in train.
