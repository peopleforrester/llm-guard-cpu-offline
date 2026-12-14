# ABOUTME: Runs .github/scripts/changes.sh, the script CI's changes job calls, against real git
# ABOUTME: histories and checks it asks for the test jobs unless every changed path is documentation.
import os
import subprocess
from pathlib import Path

import pytest

from tests.dockerfile import REPO_ROOT

SCRIPT = REPO_ROOT / ".github" / "scripts" / "changes.sh"
ZERO = "0" * 40
# The host's git configuration, hooks and identity stay out of the histories built here.
GIT_ENV = {
    "PATH": os.environ["PATH"],
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, env=GIT_ENV, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def _commit(repo: Path, files: dict[str, str | None]) -> str:
    """Writes each file, or removes it when its content is None, and commits the result."""
    for name, content in files.items():
        path = repo / name
        if content is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
    _git(repo, "add", "--all")
    _git(repo, "commit", "--quiet", "--message", "change")
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path) -> Path:
    _git(tmp_path, "init", "--quiet", "--initial-branch", "staging")
    return tmp_path


@pytest.fixture
def base(repo) -> str:
    return _commit(
        repo,
        {
            "README.md": "readme\n",
            "docs/guide.txt": "guide\n",
            "Dockerfile": "FROM scratch\n",
            "src/app.py": "# a module long enough for git to follow when it moves\nVALUE = 1\n",
        },
    )


def _run(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(SCRIPT), *args], cwd=repo, env=GIT_ENV, check=False, capture_output=True, text=True)


def _tests(repo: Path, base: str, head: str) -> str:
    result = _run(repo, base, head)
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.mark.parametrize(
    "files",
    [
        {"README.md": "readme, edited\n"},
        {"decisions.md": "a first decision\n"},
        {"src/NOTES.md": "notes beside the code\n"},
        {"docs/guide.txt": "guide, edited\n"},
        {"docs/img/diagram.svg": "<svg/>\n"},
        {"README.md": "readme, edited\n", "docs/deep/er/page.html": "<p/>\n"},
        {"docs/a file with spaces.txt": "spaces\n", "docs/übersicht.txt": "not ASCII\n"},
        {"docs/guide.txt": None},
    ],
)
def test_a_change_to_documentation_alone_asks_for_no_test_job(repo, base, files):
    assert _tests(repo, base, _commit(repo, files)) == "tests=false\n"


@pytest.mark.parametrize(
    "files",
    [
        {"src/app.py": "VALUE = 2\n"},
        {"Dockerfile": "FROM scratch\nUSER 1000\n"},
        {".github/workflows/test.yml": "name: test\n"},
        {"README.md": "readme, edited\n", "src/app.py": "VALUE = 2\n"},
        {"docs/guide.txt": "guide, edited\n", "tests/unit/test_new.py": "def test_it(): pass\n"},
        # Names that only resemble the documentation paths.
        {"docs.py": "VALUE = 1\n"},
        {"mydocs/guide.txt": "guide\n"},
        {"src/docs/guide.py": "VALUE = 1\n"},
        {"notes.md.py": "VALUE = 1\n"},
        {"README.mdx": "readme\n"},
        {"src/app.py": None},
    ],
)
def test_a_change_outside_documentation_asks_for_the_test_jobs(repo, base, files):
    assert _tests(repo, base, _commit(repo, files)) == "tests=true\n"


def test_a_file_moved_out_of_the_code_into_docs_asks_for_the_test_jobs(repo, base):
    (repo / "src" / "app.py").rename(repo / "docs" / "app.py")
    assert _tests(repo, base, _commit(repo, {})) == "tests=true\n"


def test_every_commit_of_the_push_counts_not_only_the_last(repo, base):
    _commit(repo, {"src/app.py": "VALUE = 2\n"})
    head = _commit(repo, {"README.md": "readme, edited\n"})
    assert _tests(repo, base, head) == "tests=true\n"


def test_a_range_that_leaves_the_tree_as_it_was_asks_for_no_test_job(repo, base):
    original = (repo / "src" / "app.py").read_text()
    _commit(repo, {"src/app.py": "VALUE = 2\n"})
    head = _commit(repo, {"src/app.py": original})
    assert _tests(repo, base, head) == "tests=false\n"


def test_a_first_push_of_a_branch_asks_for_the_test_jobs(repo, base):
    head = _commit(repo, {"README.md": "readme, edited\n"})
    result = _run(repo, ZERO, head)
    assert (result.returncode, result.stdout) == (0, "tests=true\n")
    assert "no commit before this push" in result.stderr


def test_a_base_the_clone_does_not_hold_asks_for_the_test_jobs(repo, base):
    # A force push replaces the commit the event names as the one before it.
    head = _commit(repo, {"README.md": "readme, edited\n"})
    gone = "1234567890abcdef1234567890abcdef12345678"
    result = _run(repo, gone, head)
    assert (result.returncode, result.stdout) == (0, "tests=true\n")
    assert f"{gone} is not a commit in this clone" in result.stderr


def test_the_reason_names_the_path_that_needs_the_tests(repo, base):
    head = _commit(repo, {"README.md": "readme, edited\n", "src/app.py": "VALUE = 2\n"})
    assert "src/app.py" in _run(repo, base, head).stderr


def test_a_head_that_is_not_a_commit_fails_instead_of_deciding(repo, base):
    result = _run(repo, base, "1234567890abcdef1234567890abcdef12345678")
    assert result.returncode != 0
    assert result.stdout == ""


@pytest.mark.parametrize("args", [[], ["only-one"], ["", ""]])
def test_missing_arguments_fail_with_the_usage(repo, args):
    result = _run(repo, *args)
    assert result.returncode != 0
    assert result.stdout == ""
    assert "usage: changes.sh <base> <head>" in result.stderr
