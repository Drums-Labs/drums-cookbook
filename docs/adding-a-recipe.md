# Adding a recipe

A recipe is a folder under `examples/` with a `README.md` and an `ingest.py`.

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
copies are identical. The client uses only the standard library and talks to the project HTTP API
(`/api/w/<workspace>/projects/<project>/...`) with the standard library.

## What a recipe needs

A recipe is a folder under `examples/` with a `README.md` and an `ingest.py`. The script starts with the PEP 723 header
and carries the shared client block unchanged. Its README covers: what the dataset is (source commit and licence), the
harness, prerequisites, the exact ingest commands, how to run an evaluation, whether training is possible, and an
appendix on provenance and what is excluded. Add a row to the recipe table in the top-level README. Pin every external source to a commit.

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
