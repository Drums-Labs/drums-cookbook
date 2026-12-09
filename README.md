# Drums cookbook

Scripts that load tasks into a [Drums](https://drums.run) project. Each recipe is one folder with a README and a
single `ingest.py`, written so that you can follow it by hand or paste its link into a coding agent.

If you're new to the terms: a **task set** is the list of tasks in a project. Each task has an instruction, the
desktop **environment** it runs in, and a **verifier** that decides whether it was done. Every task is in one split:
train, validation or held-out. More in [task sets](https://console.drums.run/docs/concepts/task-sets).

## Recipes

| Recipe | What you get | Source |
|---|---|---|
| [custom-desktop-task](examples/custom-desktop-task/) | 4 hand-written desktop tasks in one JSON file. Copy it to write your own. | this repo |
| [task-factory](examples/task-factory/) | Generated tasks for Calc, Writer, Impress, files and multi-app work, with held-out kept apart from train | [drums-verifiers](https://github.com/Drums-Labs/drums-verifiers) at `5420474` |

## Run one

You need [uv](https://docs.astral.sh/uv/) and an API key with `projects:read` and `projects:write`. Each script
declares its own dependencies, so there's nothing to install.

```bash
export DRUMS_API_KEY=drums_sk_...
cd examples/custom-desktop-task
uv run ingest.py --workspace <workspace> --project <project> --dry-run   # show the plan, write nothing
uv run ingest.py --workspace <workspace> --project <project>
```

The workspace and project are the slugs in your console URL. Running a script again is safe: it reads the project
first, creates only what's missing, and prints `created`, `unchanged` or `CONFLICT` for each record. The
`drums tasks add` command in the [Python SDK](https://github.com/Drums-Labs/drums-python-sdk) reads the same task
file format.

With a coding agent: copy the setup prompt from your project's **Overview** page in the console, paste it into the
agent, then paste the recipe's link. The prompt has the agent show you what it will upload and wait for your OK.

## Before you rely on it

Uploading works today. The steps after it don't yet: uploaded tasks stay `draft` because nothing on the platform runs
the verifier check yet, so you can't freeze a task-set version or run an evaluation from them. Each recipe's README
spells out what that means for its tasks, and [docs/platform-status.md](docs/platform-status.md) has the details,
including why there's no OSWorld recipe yet.

To write a new recipe, see [docs/adding-a-recipe.md](docs/adding-a-recipe.md).

## License

Apache-2.0, see [LICENSE](LICENSE). Data and code that a recipe downloads or generates keep their own licenses,
named in that recipe's README.
