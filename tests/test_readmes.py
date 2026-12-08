"""The READMEs say what the scripts do: every recipe is documented and listed, and every pin matches the code."""
import os
import re

from conftest import ROOT

EXAMPLES = os.path.join(ROOT, "examples")
RECIPES = sorted(d for d in os.listdir(EXAMPLES) if os.path.isfile(os.path.join(EXAMPLES, d, "ingest.py")))
SECTIONS = ["## The harness", "## Prerequisites", "## Ingest", "## Evaluation", "## Training", "## Appendix: provenance and what is excluded"]


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def test_every_recipe_has_a_readme_with_every_section():
    for recipe in RECIPES:
        text = read("examples", recipe, "README.md")
        for section in SECTIONS:
            assert section in text, (recipe, section)
        assert "Licence" in text or "licence" in text.lower(), recipe


def test_the_root_readme_lists_every_recipe():
    root = read("README.md")
    for recipe in RECIPES:
        assert f"[{recipe}](examples/{recipe}/)" in root, recipe


def test_every_readme_states_what_the_platform_does_not_do_yet():
    for recipe in RECIPES:
        text = read("examples", recipe, "README.md")
        assert "Nothing on the\n   platform runs that check yet" in text or "Nothing on the platform runs that check yet" in text, recipe
        assert "No evaluation worker is deployed" in text, recipe
        assert "no Drums-run trainer is connected" in text, recipe


def test_the_factory_readme_pins_what_the_script_pins(factory):
    text = read("examples", "task-factory", "README.md")
    assert factory.VERIFIERS_COMMIT in text
    assert factory.VERIFIER_SHA256 in text
    assert factory.GENERATOR_VERSION in text
    for family in factory.PARKED_FAMILIES:
        assert f"`{family}`" in text, family
    assert factory.VERIFIERS_COMMIT[:7] in read("README.md")


def test_no_readme_calls_a_task_set_a_spec():
    for path in ["README.md"] + [os.path.join("examples", r, "README.md") for r in RECIPES]:
        assert not re.search(r"\b(task[- ]?)?specs\b", read(path), re.I), path
