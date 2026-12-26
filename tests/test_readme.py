"""The README is rendered from computed summaries, its links and commands work, and private files stay out of git."""
import re
import subprocess

import pytest

from config import ROOT
from export_bi import OUTPUTS_DIR, README, README_TEMPLATE
from load_mysql import REQUIRED_COLUMNS
from render import TOKEN, load_summaries, render

needs_git = pytest.mark.skipif(not (ROOT / ".git").exists(), reason="not a git checkout")


@pytest.fixture(scope="module")
def readme():
    return README.read_text(encoding="utf-8")


def test_readme_is_rendered_from_the_template(readme):
    template = README_TEMPLATE.read_text(encoding="utf-8")
    assert readme == render(template, load_summaries(OUTPUTS_DIR / "summary"))


def test_template_has_no_typed_metrics():
    prose = TOKEN.sub("", README_TEMPLATE.read_text(encoding="utf-8"))
    assert re.findall(r"\$\s?\d[\d.,]*|\d[\d.,]*\s?%|\d{1,3}(?:,\d{3})+", prose) == []


def test_readme_discloses_synthetic_data_near_the_top(readme):
    assert "synthetic" in readme[:1000].lower()


def test_every_local_link_and_script_exists(readme):
    links = re.findall(r"\]\((?!https?://|#)([^)#]+)", readme)
    scripts = re.findall(r"python (src/\S+\.py)", readme)
    assert links and scripts
    assert [path for path in links + scripts if not (ROOT / path).exists()] == []


def test_data_format_page_lists_exactly_the_required_columns():
    page = (ROOT / "docs" / "DATA_FORMAT.md").read_text(encoding="utf-8")
    sections = dict(re.findall(r"^## `(\S+\.csv)`\n(.*?)(?=^## |\Z)", page, re.MULTILINE | re.DOTALL))
    assert {name: re.findall(r"^\| `(\w+)` \|", text, re.MULTILINE) for name, text in sections.items()} == REQUIRED_COLUMNS


@needs_git
@pytest.mark.parametrize("path", [".env", "INTERVIEW_NOTES.md", "data/raw/invoices_raw.csv"])
def test_private_and_generated_files_are_ignored_and_untracked(path):
    assert subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT).returncode == 0
    tracked = subprocess.run(["git", "ls-files", path], cwd=ROOT, capture_output=True, text=True, check=True)
    assert tracked.stdout == ""
