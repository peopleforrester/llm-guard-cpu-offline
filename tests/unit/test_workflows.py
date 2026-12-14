# ABOUTME: Guards the CI tiers: a push or pull request runs the unit suite behind the changes job, and
# ABOUTME: the docker E2E runs only from a release or by hand, each with the command AGENTS.md declares.
import re

import pytest
import yaml

from tests.dockerfile import REPO_ROOT

WORKFLOWS = REPO_ROOT / ".github" / "workflows"
PUSH_EVENTS = {"push", "pull_request", "pull_request_target", "merge_group"}
DELIVERY_EVENTS = {"release", "workflow_dispatch"}
# What only the delivery tier may run: the E2E script and anything that needs a container runtime.
DELIVERY_ONLY = re.compile(r"tests/e2e|tests/image|\bdocker\b|\bpodman\b|\bplaywright\b|\bkind\b")


def _load(name: str) -> dict:
    workflow = yaml.safe_load((WORKFLOWS / name).read_text())
    # YAML 1.1 reads the bare key `on` as the boolean true.
    workflow["on"] = workflow.pop(True)
    return workflow


def _events(workflow: dict) -> set[str]:
    return set(workflow["on"])


def _runs(job: dict) -> list[str]:
    return [step["run"] for step in job["steps"] if "run" in step]


def _declared(label: str) -> str:
    (command,) = re.findall(rf"^{label}: `(.+)`$", (REPO_ROOT / "AGENTS.md").read_text(), flags=re.MULTILINE)
    return command


ALL = {path.name: _load(path.name) for path in sorted(WORKFLOWS.glob("*.yml"))}
TEST = ALL["test.yml"]
E2E = ALL["e2e.yml"]


def test_agents_md_declares_the_two_tiers_on_separate_lines():
    assert _declared("Test command") != _declared("E2E command")


@pytest.mark.parametrize("name", sorted(ALL))
def test_a_workflow_a_push_or_pull_request_starts_runs_nothing_of_the_delivery_tier(name):
    workflow = ALL[name]
    if not _events(workflow) & PUSH_EVENTS:
        assert _events(workflow) <= DELIVERY_EVENTS
        return
    for job_name, job in workflow["jobs"].items():
        assert "container" not in job and "services" not in job, job_name
        for run in _runs(job):
            assert not DELIVERY_ONLY.search(run), f"{name} {job_name}: {run}"


def test_the_e2e_workflow_starts_from_a_release_or_by_hand_only():
    assert _events(E2E) == DELIVERY_EVENTS
    assert E2E["on"]["release"] == {"types": ["published"]}


def test_the_e2e_workflow_runs_the_declared_e2e_command():
    (job,) = E2E["jobs"].values()
    assert "if" not in job
    assert _declared("E2E command") in _runs(job)


def test_the_push_workflow_starts_on_staging_and_main_and_on_pull_requests():
    assert _events(TEST) == {"push", "pull_request"}
    assert TEST["on"]["push"] == {"branches": ["staging", "main"]}
    # A path filter here would leave a docs-only push with no check at all.
    assert TEST["on"]["pull_request"] is None


def test_the_changes_job_always_runs_and_calls_the_script_with_the_events_range():
    job = TEST["jobs"]["changes"]
    assert "if" not in job and "needs" not in job
    assert job["outputs"] == {"tests": "${{ steps.diff.outputs.tests }}"}
    checkout, diff = job["steps"]
    # The commit before the push is only in a full clone.
    assert checkout["with"] == {"fetch-depth": 0}
    assert diff["id"] == "diff"
    assert diff["env"] == {
        "BASE": "${{ github.event.pull_request.base.sha || github.event.before }}",
        "HEAD": "${{ github.sha }}",
    }
    assert diff["run"] == '.github/scripts/changes.sh "$BASE" "$HEAD" >> "$GITHUB_OUTPUT"'


def test_every_other_job_of_the_push_workflow_waits_on_the_changes_job():
    others = {name: job for name, job in TEST["jobs"].items() if name != "changes"}
    assert set(others) == {"unit"}
    for name, job in others.items():
        assert job["needs"] == "changes", name
        assert job["if"] == "needs.changes.outputs.tests == 'true'", name


def test_the_unit_job_runs_the_declared_test_command():
    assert _declared("Test command") in _runs(TEST["jobs"]["unit"])
