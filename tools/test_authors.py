"""tools/authors.py: parsing, escaping, the two local files, and the guards
that keep names out of git.

    python3 -m pytest tools -q
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import authors  # noqa: E402

REPO = authors.REPO
CJK = "測試甲"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "slides/progress-1/data").mkdir(parents=True)
    (tmp_path / "report").mkdir()
    return tmp_path


def put_env(root: Path, text: str) -> None:
    (root / authors.ENV).write_text(text, encoding="utf-8")


# ---- parsing ----------------------------------------------------------------


def test_parse_comments_blanks_quotes():
    values = authors.parse_env(
        "# a comment\n"
        "\n"
        "AUTHOR_1=Test Person A\n"
        '  AUTHOR_2 = "Test Person B"  \n'
        "COURSE='Test Course 101'\n"
    )
    assert values == {"AUTHOR_1": "Test Person A", "AUTHOR_2": "Test Person B", "COURSE": "Test Course 101"}


def test_parse_keeps_hash_and_equals_inside_a_value():
    assert authors.parse_env("COURSE=Test Course #101 = A\n") == {"COURSE": "Test Course #101 = A"}


def test_parse_rejects_a_line_without_key_and_names_only_the_line():
    with pytest.raises(authors.AuthorsError) as error:
        authors.parse_env("AUTHOR_1=Test Person A\nTest Person B\n")
    assert "line 2" in str(error.value)
    assert "Test Person" not in str(error.value)


def test_authors_in_numeric_order_and_empty_ones_dropped():
    values = authors.parse_env("AUTHOR_10=J\nAUTHOR_2=B\nAUTHOR_1=A\nAUTHOR_3=\n")
    assert [name for _, name in authors.authors(values)] == ["A", "B", "J"]


# ---- LaTeX ------------------------------------------------------------------


def test_tex_escape():
    assert authors.tex_escape(r"A&B 50% $1 #2 a_b {x} ~ ^ \ ") == (
        r"A\&B 50\% \$1 \#2 a\_b \{x\} \textasciitilde{} \textasciicircum{} \textbackslash{} "
    )


def test_report_tex_overrides_authors_and_course():
    tex = authors.report_tex({"AUTHOR_1": "Test Person A", "AUTHOR_2": "Test Person B", "COURSE": "Test Course 101 & Lab"})
    assert r"\renewcommand{\reportauthors}{Test Person A, Test Person B}" in tex
    assert r"\renewcommand{\reportcourse}{Test Course 101 \& Lab}" in tex


def test_report_tex_leaves_the_course_alone_when_it_is_empty():
    assert "reportcourse" not in authors.report_tex({"AUTHOR_1": "Test Person A", "COURSE": ""})


def test_accented_latin_is_accepted_for_the_report():
    assert authors.pdflatex_can_set("Tést Pérson Ž")
    assert not authors.pdflatex_can_set(CJK)


# ---- the two files ------------------------------------------------------------


def test_write_both_files(root, capsys):
    put_env(root, "AUTHOR_1=Test Person A\nAUTHOR_2=Test Person B\nCOURSE=Test Course 101\n")
    assert authors.main([], root) == 0
    deck = json.loads((root / authors.DECK_FILE).read_text(encoding="utf-8"))
    assert deck == {"authors": ["Test Person A", "Test Person B"], "course": "Test Course 101"}
    assert "Test Person A, Test Person B" in (root / authors.REPORT_FILE).read_text(encoding="utf-8")
    assert "Test" not in capsys.readouterr().out          # no name on the terminal


def test_missing_env_is_an_error_and_writes_nothing(root, capsys):
    assert authors.main([], root) == 1
    assert "authors.env not found" in capsys.readouterr().err
    assert not (root / authors.DECK_FILE).exists()
    assert not (root / authors.REPORT_FILE).exists()


def test_env_without_an_author_is_an_error(root, capsys):
    put_env(root, "AUTHOR_1=\nCOURSE=Test Course 101\n")
    assert authors.main([], root) == 1
    assert "AUTHOR_1" in capsys.readouterr().err


def test_clear_removes_both_and_can_run_twice(root):
    put_env(root, "AUTHOR_1=Test Person A\n")
    authors.main([], root)
    assert authors.main(["--clear"], root) == 0
    assert not (root / authors.DECK_FILE).exists()
    assert not (root / authors.REPORT_FILE).exists()
    assert (root / authors.ENV).exists()                  # the source is kept
    assert authors.main(["--clear"], root) == 0


def test_status_says_named_or_public_without_names(root, capsys):
    authors.main(["--status"], root)
    out = capsys.readouterr().out
    assert "authors.env: absent" in out and out.count("public") == 2
    put_env(root, "AUTHOR_1=Test Person A\nCOURSE=Test Course 101\n")
    authors.main([], root)
    capsys.readouterr()
    authors.main(["--status"], root)
    out = capsys.readouterr().out
    assert "authors.env: present" in out and out.count("named (") == 2
    assert "Test" not in out


# ---- a name that is not in Latin script -----------------------------------------


def test_non_latin_name_goes_to_the_deck_and_stops_the_report(root, capsys):
    put_env(root, "AUTHOR_1=Test Person A\n")
    authors.main([], root)                                # leaves a report file behind
    put_env(root, f"AUTHOR_1={CJK}\nAUTHOR_2=Test Person B\nCOURSE=Test Course 101\n")
    assert authors.main([], root) == 1
    err = capsys.readouterr().err
    assert "romanized" in err and "AUTHOR_1_ROMAN" in err and "AUTHOR_2_ROMAN" not in err
    assert CJK not in err
    deck = json.loads((root / authors.DECK_FILE).read_text(encoding="utf-8"))
    assert deck["authors"] == [CJK, "Test Person B"]
    assert CJK in (root / authors.DECK_FILE).read_text(encoding="utf-8")   # not \u escapes
    assert not (root / authors.REPORT_FILE).exists()      # the stale one is gone


def test_non_latin_name_with_a_romanized_form(root):
    put_env(root, f"AUTHOR_1={CJK}\nAUTHOR_1_ROMAN=Test Person A\nCOURSE={CJK}\nCOURSE_ROMAN=Test Course 101\n")
    assert authors.main([], root) == 0
    deck = json.loads((root / authors.DECK_FILE).read_text(encoding="utf-8"))
    assert deck == {"authors": [CJK], "course": CJK}
    tex = (root / authors.REPORT_FILE).read_text(encoding="utf-8")
    assert r"\reportauthors}{Test Person A}" in tex and r"\reportcourse}{Test Course 101}" in tex
    assert CJK not in tex


# ---- the repository: names cannot be committed, sources keep the placeholders ------

LOCAL = [
    "authors.env",
    authors.DECK_FILE,
    authors.REPORT_FILE,
    "report/main-named.pdf",
    "report/main-named.aux",
    "slides/progress-1/out/progress-1.named.pdf",
]


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
@pytest.mark.parametrize("path", LOCAL)
def test_local_files_are_ignored_by_git(path):
    run = subprocess.run(["git", "check-ignore", "-q", path], cwd=REPO)
    assert run.returncode == 0, f"{path} is not git-ignored"


def test_example_file_is_empty_of_names():
    values = authors.parse_env((REPO / "authors.env.example").read_text(encoding="utf-8"))
    assert values == {"AUTHOR_1": "", "AUTHOR_2": "", "COURSE": ""}


def test_sources_keep_the_placeholders_and_the_credit():
    slide = (REPO / "slides/progress-1/index.html").read_text(encoding="utf-8")
    assert '<span data-authors>AUTHOR 1 · AUTHOR 2</span> · Claude (Anthropic)' in slide
    assert '<p class="course" data-course>COURSE</p>' in slide
    tex = (REPO / "report/main.tex").read_text(encoding="utf-8")
    assert r"\newcommand{\reportauthors}{[Author names]}" in tex
    assert r"\InputIfFileExists{authors.local.tex}" in tex
    assert "pdfauthor={}" in tex
    assert "Claude (Anthropic)" in tex
