"""Every recipe carries the same API client, copied, so that each script stays one self-contained file."""
import os
import re

from conftest import ROOT

BLOCK = re.compile(r"# ==== BEGIN shared.*?# ==== END shared ====", re.S)


def test_the_shared_client_is_identical_in_every_recipe():
    blocks = {}
    examples = os.path.join(ROOT, "examples")
    for recipe in sorted(os.listdir(examples)):
        script = os.path.join(examples, recipe, "ingest.py")
        if os.path.isfile(script):
            found = BLOCK.findall(open(script, encoding="utf-8").read())
            assert len(found) == 1, recipe
            blocks[recipe] = found[0]
    assert len(blocks) >= 2
    assert len(set(blocks.values())) == 1, sorted(blocks)


def test_every_script_declares_inline_dependencies_and_no_secret():
    examples = os.path.join(ROOT, "examples")
    for recipe in sorted(os.listdir(examples)):
        text = open(os.path.join(examples, recipe, "ingest.py"), encoding="utf-8").read()
        assert text.startswith("#!/usr/bin/env python3\n# /// script\n"), recipe
        assert "# requires-python" in text and "# dependencies" in text, recipe
        assert not re.search(r"drums_[a-z]+_[A-Za-z0-9]{20,}", text), recipe
