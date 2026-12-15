# Decisions

## 2026-10-24: test dependencies

The repository had no tests. These are test-only dependencies; none reaches either image.

| Package | Pin | Why |
|---|---|---|
| pytest | 9.1.1 | Runner for both suites; current release. |
| ruff | 0.17.2 | Lint for the tests. The vendored `src/` stays as upstream wrote it and is not linted. |
| pydantic | 2.11.4 | Same pin as `src/pyproject.toml`, so the config loader is tested against what the image runs. |
| pyyaml | 6.0.2 | Same reason as pydantic. |
| structlog | 26.1.0 | `src/pyproject.toml` allows `>=24`; this is what a fresh build resolves today. |
| httpx | 0.28.1 | E2E only: FastAPI's `TestClient` needs it. |

The light suite runs on Python 3.12, the interpreter in `python:3.12-slim`, and needs neither torch
nor llm-guard: it checks the Dockerfiles statically and exercises the config loader.

The E2E suite installs torch from the CPU index and then `src[cpu]`, in the Dockerfile's order and
with the Dockerfile's torch pin, fetches the weights from the model image the Dockerfile pins by
digest, and scans inside `unshare -rn`.

## 2026-10-24: the E2E builds the image

The venv scan cannot see layer-level regressions, such as a missing COPY into the runtime stage, so
`tests/e2e/run.sh` then runs `docker build`, starts the image with `--network none` and the
PromptInjection-only config copied in, and scans through `docker exec` (`tests/image/`). It needs a
`docker` CLI that can build and run, and fails before installing anything when `docker info` does
not answer. The agent sandbox has no such runtime (docker.sock is permission-denied, and rootless
podman lacks a subordinate uid range), so the full E2E runs only on a host that has one.
digest, and scans inside `unshare -rn`. It does not build the image: building needs a container
runtime with subordinate uids, which the agent sandbox does not have, and the property under test,
scanning with no network, is a property of the install and the weights rather than of the layers.

## 2026-10-24: the image's default config is ours, not upstream's

Issue #3: the image copied upstream's `src/config/scanners.yml`, which enables about thirty scanners.
Every one but PromptInjection fetches its model from huggingface.co on first use, so under
`--network none` the first scan failed even though the image reported healthy.

The image now copies `config/scanners.yml`, a packaging-owned file: upstream's `app`, `rate_limit`,
`auth`, `tracing` and `metrics` sections unchanged except `lazy_load`, PromptInjection alone with
`model_path: ${WIB_PI_MODEL_DIR}`, and no output scanners. `src/config/scanners.yml` stays verbatim,
because `src/` is a verbatim copy of upstream. `lazy_load` defaults to false, as in the cluster's
ConfigMap, so a missing model fails the start instead of the first scan. The E2E suite scans with
this file rather than a config written for the test.
## 2026-10-24: `--factory` through the environment, not by patching `src/entrypoint.sh` (#7)

`src/entrypoint.sh` starts `uvicorn app.app:create_app` without `--factory`. Under uvicorn 0.34.2 a
TypeError raised inside `create_app()`, such as a scanner missing a required parameter, is swallowed
and the factory itself is served, so the pod stays up answering 500 with the wrong error. uvicorn
reads every flag from a `UVICORN_*` variable (`auto_envvar_prefix="UVICORN"`), so the Dockerfile sets
`UVICORN_FACTORY=true` and uvicorn exits 1 with `Error loading ASGI app factory: <the real error>`.

This keeps `src/` verbatim, which the README states, and is one line in the file this repository
owns. Editing the vendored script would have made that claim false; a second, packaging-owned
entrypoint would have left a dead copy of upstream's beside it.

| Package | Pin | Why |
|---|---|---|
| uvicorn | 0.34.2 | Unit suite only: the entrypoint test runs the vendored script, and this is `src/pyproject.toml`'s pin. |
## 2026-10-25: question 721, one uvicorn worker per container (#8)

**Question 721:** When the llm-guard image is started with APP_WORKERS above 1, should it refuse to
start, check the app once before forking workers, or stay as it is with the limitation written down?

**Answer:** Refuse to start above 1.

**Decided by:** hecaton's research under Michael's standing rules, not by Michael.

**What it changes:** The Dockerfile's ENTRYPOINT checks `APP_WORKERS` before it hands over to the
vendored `entrypoint.sh`. Unset, empty, or `1` runs `./entrypoint.sh` as before. Any other value
exits 1 with a message saying the image runs one worker per container and scaling is done with
replicas. Above one worker, uvicorn 0.34.2 runs a supervisor whose `keep_subprocess_alive()`
respawns every worker that dies. A `create_app()` error therefore repeated about four times a second
and never exited, and the pod never crash-looped. Each worker would also load its own copy of the
classifier, which the deployed limits of 1 CPU and 3 GiB do not allow. No deployment set more than
one worker when this was decided. The check sits in the Dockerfile so `src/` stays verbatim.

| Package | Pin | Why |
|---|---|---|
| uvicorn | 0.34.2 | Unit suite only: the worker test runs the vendored script through the image's ENTRYPOINT, and this is `src/pyproject.toml`'s pin. |
## 2026-10-25: `exec` added to the image's copy of `entrypoint.sh`, not to `src/` (#9)

`src/entrypoint.sh` starts uvicorn without `exec`, so bash stays PID 1 and uvicorn is its child. The
kernel delivers a signal to a PID namespace's init only if init handles it, and bash installs no
SIGTERM handler, so a container runtime's SIGTERM did nothing and the pod waited out its grace period
for SIGKILL. `tests/e2e/test_entrypoint_sigterm.py` reproduced this: uvicorn ran as PID 2 and was
still running 30 seconds after PID 1 got SIGTERM.

The runtime stage now runs `sed 's/^uvicorn /exec uvicorn /'` on its copy of the script, and a
`grep` fails the build if upstream's line no longer matches. uvicorn becomes PID 1 and shuts down
gracefully on SIGTERM. `src/` stays verbatim, which the README states, and the image still runs
upstream's script, so `APP_WORKERS` and the flags keep coming from it.

Rejected: an ENTRYPOINT that runs uvicorn itself would duplicate upstream's command line and leave a
dead copy of the script in the image. An init such as tini or dumb-init forwards SIGTERM to bash,
which dies at once without signalling its child, and the init exits with it, so uvicorn is killed
mid-shutdown.

| Package | Pin | Why |
|---|---|---|
| uvicorn | 0.34.2 | Unit suite only: the entrypoint test runs the image's script, and this is `src/pyproject.toml`'s pin. |

## 2026-10-29: correction to "the E2E builds the image"

The 2026-10-24 entry "the E2E builds the image" ends with three lines left over from an earlier draft
("digest, and scans inside `unshare -rn`. It does not build the image: ..."). They are superseded and
wrong: `tests/e2e/run.sh` does build the image (step 5/6) and scans through it under
`--network none` (step 6/6). On 2026-10-29 the full run passed on a host with a working Docker: 14
venv scans, the build, and 11 image scans. Prior entries stay as written, per the append-only rule.

## 2026-10-29: image source labels name this repository

Both Dockerfiles set `org.opencontainers.image.source` to Unleash_an_Agent_Watch_It_Burn, where the
packaging lived before it got its own repository. They now name
`peopleforrester/llm-guard-cpu-offline`, so the label leads to the Dockerfile that built the image.

## 2026-10-29: main promoted by hand to 0750303

`ship.sh promote` counted GitHub's Dependabot and Dependency Graph runs as CI, so with no workflow
in this repository it waited for a run on the staging tip that never comes (filed as
peopleforrester/llm-coding-workflow#436). Promoted by hand with the same checks: `origin/main` was
an ancestor of the tip, the tip was `origin/staging` exactly, the five commits were the ones audited,
and the full E2E passed on that commit. `git push origin 0750303:main`, a fast-forward.

## 2026-10-29: CI on GitHub-hosted runners (#5)

`.github/workflows/test.yml` runs the unit suite and `tests/e2e/run.sh` on `ubuntu-24.04`, on push to
staging and main and on pull requests. Hosted rather than the fleet's `[self-hosted, general]`: the
repository is public, so fork pull requests must not reach a self-hosted runner, and the fleet runner
could not reach the docker daemon (#11). Public repositories run hosted minutes at no cost. The E2E
job lifts Ubuntu 24.04's AppArmor block on unprivileged user namespaces, which `unshare -rn` needs,
and removes the runner's preinstalled Android SDK, .NET and GHC for disk.

## 2026-10-29: PR #10 closed, alert tracked in #13

Dependabot's PR bumped only `opentelemetry-api` to 1.45.1 in `src/pyproject.toml`, which does not
resolve: `opentelemetry-sdk==1.33.1` pins the api exactly. It also edited the vendored `src/`. The
advisory (alert #1, unbounded tracestate parsing, medium) is tracked in #13 as one coherent
OpenTelemetry upgrade.

## 2026-10-29: OpenTelemetry upgraded through packaging-owned overrides, `src/` stays verbatim (#13)

Dependabot alert #1 (medium): opentelemetry-api 1.33.1 parses the W3C `tracestate` header in quadratic
time with no length bound, and `FastAPIInstrumentor` extracts it from every request, so any caller
can send one. 1.45.1 fixes it and discards a `tracestate` longer than 8192 characters.

**Decided:** the upgrade lands in `overrides.txt`, a packaging-owned file that the Dockerfile and
`tests/e2e/run.sh` apply with `uv pip install --override`. `src/pyproject.toml` stays as upstream
wrote it, and the README's verbatim claim stays true. This follows #7, #8 and #9, which each kept
`src/` verbatim and made the change in a file this repository owns.

Why overrides and not a constraint: a pip constraint only narrows. Against upstream's
`opentelemetry-sdk==1.33.1`, which pins the api exactly, a constraint of `>=1.45.1` fails the
resolve, which is what sank PR #10. An override replaces every requirement on the package, upstream's
and those of its dependencies. pip has no override option, so the builder stage installs uv as root
into the system Python. The venv that ships never contains it.

The set moves as one release, because the 1.x packages and the 0.x b-releases pin one another
exactly: opentelemetry-api, -sdk and -exporter-otlp-proto-http to 1.45.1, and
-instrumentation-fastapi and -exporter-prometheus to 0.66b1. opentelemetry-sdk-extension-aws 2.1.0
and opentelemetry-propagator-aws-xray 1.0.2 accept any 1.x (`~=1.12`), so they stay at upstream's pins.

Rejected: editing `src/pyproject.toml` and narrowing the README's verbatim claim. That would close
the alert on its own and keep the installed metadata consistent, but it edits the vendored copy, and
the README change is public prose.

Costs, accepted: the dependency graph still reads `src/pyproject.toml`, so alert #1 does not close
when this merges. It has to be dismissed as inaccurate, citing this entry, and any later alert on
an overridden pin needs the same handling. The installed `llm-guard-api` metadata still states
upstream's pins, so `pip check` in the image reports the five packages.

Tests: the unit suite checks the overrides (exact pins, the whole release, api at least 1.45.1) and
that both installs apply them. The venv E2E checks that a request continues the caller's trace,
that an oversized `tracestate` is discarded with the library's warning, and that `/metrics` counts
requests. The image E2E checks the installed api version and `/metrics` through the built image.

| Package | Pin | Why |
|---|---|---|
| uv | 0.13.6 (2026-10-27) | Builder stage only: applies `overrides.txt`, which pip cannot. Current release. |
| opentelemetry-api, -sdk, -exporter-otlp-proto-http | 1.45.1 (2026-10-06) | First release with the tracestate fix; current. |
| opentelemetry-instrumentation-fastapi, -exporter-prometheus | 0.66b1 (2026-10-06) | Cut with 1.45.1, and they pin it. |

## 2026-10-29: the zero-shot weights image reads the Hub, checksum-pinned

`model-zero-shot/` mirrors MoritzLaurer/deberta-v3-base-zeroshot-v2.0 at the revision llm-guard 0.3.16
pins for BanTopics. `model/` copies its bytes from an earlier guard image of ours, but no image of ours
has ever carried these weights, so the mirror has to read them from Hugging Face once. It does so with
`ADD --checksum=sha256:...` per file in a scratch stage: the builder refuses any byte that differs, the
image still executes nothing, and no download tool enters the build. The guard Dockerfile itself keeps
its rule of never touching the Hub; it will take these weights by digest from the pushed mirror.

The E2E suite reads the same seven URLs and checksums out of `model-zero-shot/Dockerfile`, so it scans
the bytes the mirror will hold. Its scan session starts the API from the shipped `config/scanners.yml`
with one BanTopics scanner appended, `model_path: ${WIB_ZS_MODEL_DIR}`, so the injection, auth and
telemetry tests run with both scanners loaded. The shipped config gains BanTopics only once the guard
image carries the weights, because with `lazy_load: false` a missing model stops the start. No new
dependency.

## 2026-10-29: llm-guard-0.3.16-cpu.4 published

Built from `46083a4` with `--pull --no-cache`, pushed as
`ghcr.io/peopleforrester/watch-it-burn:llm-guard-0.3.16-cpu.4@sha256:3322db6af60c2fc935f2208d0c4a84198b29e93307ab2e88debdd045a919ae9f`
and signed with cosign 2.6.5; `cosign verify --key` with the workshop key passes. It carries the #7,
#8 and #9 fixes, PromptInjection only, and predates the #13 OpenTelemetry overrides. Measured: 1,274
MB compressed, trivy 0 critical and 27 unique critical-and-high. A first build from cached layers had
one critical, an older certifi and pip CA bundle (GHSA-6q48-6c7w-9gw2), which a no-cache build
cleared, so the build instructions now pass `--pull --no-cache`. The workshop itself runs
lab-platform's `llm-guard:v1` since Unleash_an_Agent_Watch_It_Burn#652; cpu.4 was published anyway.

## 2026-10-29: BanTopics wired into the guard image (#15, #16)

`ghcr.io/peopleforrester/watch-it-burn:llm-guard-model-zeroshot-8e7e5af5` was built from
`model-zero-shot/` and pushed, digest
`sha256:c01ca9644bb1c93601a1b333339a3a2aacd63a287e057a4a124f5f08b33c7ca8`. The guard Dockerfile pins
it as `ZERO_SHOT_IMAGE`, a global ARG because a FROM can only name an ARG declared before the first
FROM, and copies `/model` and its license to `/home/user/models/zero-shot` (`WIB_ZS_MODEL_DIR`). The
shipped `config/scanners.yml` runs BanTopics (`topics: ["violence"]`, threshold 0.8, upstream's
example values) after PromptInjection, so the offline E2E no longer appends it. The image suite now
starts the container on the shipped config and checks, per #16, that BanTopics blocks inside the
image, that the baked files match `model-zero-shot/`'s checksums, readiness within 120 s and
`/home/user` under 3,600 MiB.

Measured on the E2E build, 2026-10-29: ready in 15.7 to 16.0 s over three starts with both
classifiers, on a 16-core host at load average 24 to 31; `/home/user` 3,110 MiB (venv 1,671,
prompt-injection 724, zero-shot 715). The tag is `llm-guard-0.3.16-cpu.5` per question 907 on #15,
since cpu.4 was already published PromptInjection-only.

## 2026-11-01: llm-guard-0.3.16-cpu.5 signed and published

`ghcr.io/peopleforrester/watch-it-burn:llm-guard-0.3.16-cpu.5@sha256:4c66fd0f0846c2c829952e562fd076f37ca8f7e41fb6ecfbb5a1f28cb8579791`,
built from `31962f2` with `--pull --no-cache`, was signed with cosign 2.6.5 (tlog index 3635423963).
`cosign verify --key` with the workshop key passes, including the transparency log check. Measured
2026-10-29 on that build: 1,650 MB compressed, trivy 0 critical and 27 unique critical-and-high, ready
in 16 to 19 s on the shipped config. The README now names cpu.5 as the current image and keeps cpu.4
as the last PromptInjection-only build.

## 2026-11-15: OpenTelemetry overrides moved to 1.45.2 past the traceparent fix (#19)

Dependabot alert #2 (GHSA-mf5v-w3w3-f6cg, CVE-2026-126360, medium): up to and including 1.45.1,
opentelemetry-api's `TraceContextTextMapPropagator.extract()` matches `traceparent` with a regex that
backtracks in quadratic time on a long whitespace run with an embedded newline. A conforming HTTP
header cannot carry the newline, so the API's own FastAPI path is not the demonstrated exposure, but
the installed version is what the alert reads and what consumers inherit:
Unleash_an_Agent_Watch_It_Burn raises it as its alert 305 through the `images/llm-guard` submodule.
1.45.2 (2026-10-29) rejects a `traceparent` longer than 512 characters before matching and drops the
overlapping suffix expressions.

**Decided:** the same route as #13. `overrides.txt` moves the whole set to the 1.45.2 release:
opentelemetry-api, -sdk and -exporter-otlp-proto-http to 1.45.2, -instrumentation-fastapi and
-exporter-prometheus to 0.66b2. `src/pyproject.toml` stays as upstream wrote it. A
`uv pip compile --override overrides.txt` of `src/pyproject.toml[cpu]` on Python 3.12 resolves every
opentelemetry package to 1.45.2 or 0.66b2, with -sdk-extension-aws 2.1.0 and -propagator-aws-xray
1.0.2 still at upstream's pins. As with alert #1, the dependency graph reads `src/pyproject.toml`,
so alert #2 does not close on merge and has to be dismissed as inaccurate, citing this entry.

Tests: the unit suite checks the api override is at least 1.45.2. The venv E2E sends a version-01
`traceparent` of 568 characters, which 1.45.1 accepts and continues and 1.45.2 discards with its
warning, and checks the request starts a fresh trace. The image E2E checks the installed api is at
least 1.45.2.

| Package | Pin | Why |
|---|---|---|
| opentelemetry-api, -sdk, -exporter-otlp-proto-http | 1.45.2 (2026-10-29) | First release with the traceparent fix; current. |
| opentelemetry-instrumentation-fastapi, -exporter-prometheus | 0.66b2 (2026-10-29) | Cut with 1.45.2, and they pin it. |

## 2026-11-15: A test checks that Unleash_an_Agent_Watch_It_Burn#1475 names the #19 commit (#21)

#19's last criterion is a handoff: the commit that moved OpenTelemetry to 1.45.2 is named on
Unleash_an_Agent_Watch_It_Burn#1475, so that repo can move its `images/llm-guard` submodule pointer to
it. No file here records that, so only the consumer's issue can show it.

**Decided:** `tests/handoff/test_unleash_1475.py` reads the issue and its comments through the public
GitHub API and fails unless one of them carries the commit's sha, whole or as a prefix of 7 or more
characters. It also checks that the commit is published here and its message closes #19. The sha is
pinned in the test rather than found with `git log`, because CI's checkout is shallow and would not
hold it. It needs the network, so it runs as the last step of `tests/e2e/run.sh`, outside the
no-network E2E, with CI's job token to stay clear of the anonymous rate limit. Standard library only.

## 2026-11-17: Alert #2 is dismissed as inaccurate, naming the commit that carries 1.45.2 (#20)

The 2026-11-15 entry (#19) leaves alert #2 open by design, because the dependency graph reads
`src/pyproject.toml` and its 1.33.1 pin. The commit carrying the 1.45.2 overrides is
ea3cad36ee152d424ace9140527d3c9db75b80a2, on main since 2026-11-16.

**Decided:** the alert is dismissed with reason `inaccurate` and this comment, so the alert, the
commit and the decision can each be found from the others:

> The image installs opentelemetry-api 1.45.2 through overrides.txt (commit
> ea3cad36ee152d424ace9140527d3c9db75b80a2); src/pyproject.toml keeps upstream's 1.33.1 pin by
> design. See decisions.md, 2026-11-15 entry.

Superseded by the 2026-12-14 entry below: the dismissal was never made.

## 2026-12-14: Alert #2 closes by its fix: `src/pyproject.toml` states the pins `overrides.txt` installs (#20)

The dismissal the 2026-11-17 entry decided cannot be made. Michael ruled on 2026-10-11 that Dependabot
alerts are fixed and never dismissed, and hecaton refuses the dismissal for every run and counts one
as a failed validation (hecaton's `docs/spec/01-executor.md`, "Dependency security alerts", and
hecaton#931, which was written about this issue). Its rule names this case: where a file Dependabot
does not read already installs the fixed version, the manifest the alert names carries it too. The
same ruling keeps alerts away from Michael, so this was not asked as a question.

**Decided:** the five OpenTelemetry pins in `src/pyproject.toml` move to what `overrides.txt`
installs: opentelemetry-api, -sdk and -exporter-otlp-proto-http 1.45.2, -instrumentation-fastapi and
-exporter-prometheus 0.66b2, under a comment in the file that says they are this repository's and
not upstream's. GitHub closes alert #2 as fixed once the change is on main. This reverses the
alternative the 2026-10-29 entry (#13) rejected, and the same handling applies to any later alert on
an overridden pin. The README and the Dockerfile now say `src/` is verbatim except those five pins.

`overrides.txt` and `uv pip install --override` stay. The install is unchanged:
`uv pip compile --extra cpu` of `src/pyproject.toml` on Python 3.12 gives the same 152 pins with
the overrides, without them, and from the manifest as it was before this change with them. The
installed `llm-guard-api` metadata now states the versions installed, so `pip check` no longer
reports the five packages. The overrides are not dropped for pins the manifest already states,
because that changes the Dockerfile's install step.

Alert #1 reads the same manifest, which is now outside its range as well.

Tests: the unit suite checks that every pin in `overrides.txt` is the pin `src/pyproject.toml` states.

Result: with 025b693 on main, GitHub marked both alerts `fixed`, with no dismissal reason: alert #2
(GHSA-mf5v-w3w3-f6cg) at 2026-12-14T01:47:15Z and alert #1 (GHSA-xcq7-p3pf-p88h) at
2026-12-14T01:47:14Z. Alert #2 was never dismissed.

## 2026-12-14: The docker E2E runs at delivery, and a docs-only push runs no test job (#22)

The rule (Michael, 2026-12-04): checks scale with what changed. End-to-end tests and Docker image
builds never run on a push or a merge, only at delivery or by hand, and a push that changes only
`*.md` or `docs/**` runs none of the test jobs. Until now `test.yml` ran the unit suite and
`tests/e2e/run.sh` on every push to staging and main and on pull requests: 23 runs, median 4.5 min.

**Decided:**

- `.github/workflows/e2e.yml` holds the E2E job as it was and starts from a published release or
  `workflow_dispatch` only. This repository has cut no GitHub release so far: cpu.4 and cpu.5 were
  built, pushed and signed by hand. So the E2E no longer runs unless someone starts it, and the
  README's Building section now says to start it before an image is published:
  `gh workflow run e2e.yml --ref <branch>`.
- `.github/workflows/test.yml` keeps its triggers and gains a first job, `changes`, that always runs
  and succeeds. It calls `.github/scripts/changes.sh <base> <head>`, which prints `tests=false` when
  every path changed between the two commits is Markdown or under `docs/`, and `tests=true`
  otherwise. The unit job runs only on `tests=true`. A workflow-level `paths-ignore` was not used:
  it reports no check at all on a docs-only push, and hecaton waits on the check.
- `*.md` is read as Markdown at any depth, not only at the root, so `src/README.md` is documentation
  too.
- When the range cannot be read, the tests run: a first push of a branch names an all-zero commit
  before it, and a force push names one the clone does not hold. A file moved from code into `docs/`
  counts under both names (`--no-renames`), so it still runs the tests.

**Cost accepted:** `tests/unit/test_model_dockerfile.py` checks that `README.md` carries the same
provenance hashes as `model/Dockerfile` and `model/LICENSE.model`. A push that edits only the README
no longer runs it, so a wrong hash there shows on the next push that touches anything else.

**Still to record on #22:** the median push time after the change, over the first 10 `test` runs a
push starts once this is on staging, against the 4.5 min before. The reading, each run's time from
created to last update:

    gh run list -R peopleforrester/llm-guard-cpu-offline --workflow test.yml --event push \
      --json createdAt,updatedAt,conclusion,headSha --limit 30

Tests: `tests/unit/test_changes.py` runs the script against real git histories;
`tests/unit/test_workflows.py` reads both workflows and fails if one that a push or pull request
starts runs the E2E or docker, or if the E2E workflow gains another trigger.

## 2026-12-15: question 3759: issue #20's criterion becomes "alert #2 is closed as fixed" (#20)

Question 3759 asked whether #20's one criterion, that Dependabot alert #2 be dismissed as inaccurate,
should be reworded to say the alert is closed as fixed, so the issue can close. The dismissal is
refused by the standing rule that alerts close only by their fix, and alert #2 has been `fixed` since
2026-12-14T01:47:15Z, so it can no longer be dismissed either.

**Answer:** reword to "closed as fixed" and close. Decided by hecaton's research under Michael's
standing rules, not by Michael.

**Changes:** #20's criterion now reads "Dependabot alert #2 is closed as fixed, with the commit that
closed it recorded in decisions.md". The issue body keeps the original wording, marked as replaced,
so the record shows the dismissal was never made. The commit that closed it is 025b693, recorded in
the 2026-12-14 entry for #20.
