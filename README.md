# apiary-build

Base images and shared CI for the [APIARY](https://github.com/Xore-Inc/APIARY) repositories. Nothing here runs in production: the other repositories pin the images by digest and the workflows by commit.

| Folder | Contents |
|---|---|
| `base-images/` | upstream images with their distribution's security updates, published as `ghcr.io/xore-inc/base-<name>` |
| `.github/workflows/reuse-*.yml` | workflows the other repositories call |
| `tools/` | the scripts behind them; each one explains itself in its header |

## Use it from a module repository

```yaml
# .github/workflows/ci.yml
name: CI
on:
  push: {branches: [main]}
  pull_request: {types: [opened, reopened, synchronize, edited, labeled, unlabeled]}
permissions: {}
jobs:
  gates:
    uses: Xore-Inc/apiary-build/.github/workflows/reuse-gates.yml@<commit>
    permissions: {contents: read, pull-requests: read}
  main-green:
    if: github.event_name == 'pull_request'
    uses: Xore-Inc/apiary-build/.github/workflows/reuse-main-green.yml@<commit>
    permissions: {actions: read, contents: read}
    with: {workflows: ci.yml}
  images:
    uses: Xore-Inc/apiary-build/.github/workflows/reuse-images.yml@<commit>
    permissions: {contents: write, packages: write, id-token: write, attestations: write}
```

What a pin does not move by itself, a second workflow calls on a schedule:

```yaml
# .github/workflows/weekly.yml
name: Weekly checks
on:
  schedule: [{cron: "15 4 * * 1"}]
  workflow_dispatch:
permissions: {}
jobs:
  weekly:
    uses: Xore-Inc/apiary-build/.github/workflows/reuse-weekly.yml@<commit>
    permissions: {contents: read}
```

Dependabot moves `<commit>`. Add the module's own tests as further jobs and one last job that needs them all; that last job is the required check.

### Images

`.github/images.yml` has one row per image:

```yaml
images:
  - image: endlessh-honeypot        # ghcr.io/xore-inc/honeypot-endlessh-honeypot
    context: addons/endlessh/image  # no file in here may pin an image
    smoke: addons/endlessh/smoke.sh # optional; gets IMAGE, must exit 0
```

`dockerfile`, `stamp` (passes `GIT_SHA`), `findings` (a reason to accept fixable vulnerabilities) and `hold` (a reason why a person moves the pin; the bump only names the new digest) are optional.

- **Pull request:** builds, tests and scans the images whose context or row changed.
- **Push to main** (and a schedule or manual run there, or on a `v*` tag; any other branch only builds)**:** publishes the images whose source isn't in the registry yet, with SBOM, provenance and a signed attestation (below), then pushes a branch `bump/images-<run>` that pins the new digests in every YAML and JSON file.
- **`full: true`:** rebuilds everything without a cache. Call it on a schedule for security updates.

The organization doesn't let workflows open pull requests. `tools/bump-pr.sh Xore-Inc/<repository>` opens one for the newest bump branch, by hand or from a timer, and deletes the `bump/images-*` branches older than the newest.

### Verify an image

The digests published from `main` carry a signed build provenance attestation that names the repository, commit and workflow they were built from. Anyone can check one:

```bash
gh attestation verify oci://ghcr.io/xore-inc/<image>@sha256:<digest> \
  --repo Xore-Inc/<module repository> --signer-repo Xore-Inc/apiary-build
```

A base image (`base-<name>`) is built here, so its `--repo` is `Xore-Inc/apiary-build`. The command exits non-zero for a digest that repository's workflows did not publish. The attestation covers the digest the push reported, which is the image index; the manifests under it have none of their own. The SBOM is part of that index, so the same signature covers it.

### `platform.json`

What the platform must know about a module: stacks, ports, subnets, images and configs, read from the `stack.yml` files, plus what `platform.extra.json` adds. A repository with its own generator passes it to the workflows as `render`, one command that rewrites every generated file; CI fails when that changes something.

```bash
tools/platform_file.py build --repo apiary-sensors --write   # in the module repository
tools/platform_file.py check */platform.json --nodes modules/nodes.json   # in APIARY: no port or subnet twice
```

The `node` of a port is a host name, a label (`sensor=true`), several rules a host has to meet together (`gpu=true & zone=b`), or empty for a service that may run anywhere. A port the swarm publishes itself (no `mode: host`) is open on every host, so its `node` is empty too. Two stacks may use one port only if they are certain to be on different hosts. `--nodes` says which hosts carry a label, `{"sensor=true": ["host-a"]}`; a label it doesn't list counts as "could be the same host", and the message names it.

A `stack.yml` outside `stacks/<name>/` names its stack with a top-level `x-apiary-stack: <name>`.

### Safety exceptions

`tools/safety.py` refuses secrets, private files and the addresses of our own deployment. Decoy files and test values go into `.github/safety.yml` with a reason. An exception that matches nothing fails the check.

### Checks and their lists

The gates run these on every module, each on the tracked files; each script explains itself. What a module needs on purpose it lists in its `.github/`, with the reason:

| Check | When | List in the module |
|---|---|---|
| Python locks match their requirements (`python-locks.sh`) | every run | `python-locks`: one entry per lock; a lock without one fails |
| Compose and stack files grant no more than listed (`check-compose-misconfig.py`) | every run | `compose-exceptions.yml`: `file`, `service`, `rule`, `reason`; an entry that matches nothing fails |
| Stack conventions (`check-swarm-stacks.py`) | every run | `config-versions.json`: `check-swarm-stacks.py --record-configs` |
| Backend worker loops boot, `Z` timestamps are UTC, relative links resolve | every run | |
| Workflows: actionlint, zizmor, full version comments on pins | every run | |
| No new vulnerable dependency; no added or changed base image with more findings | pull request | |
| Audit of all dependencies (`dependency-audit.sh`), scan of all base images | weekly | |

## Base images

`base-images/images.yml` lists them, and `base-images/README.md` says where they differ from upstream. The workflow checks every day at 02:20 UTC and rebuilds an image when its Dockerfile changed, its upstream tag moved, or a fixable vulnerability was published: critical or high anywhere, medium in the distribution's packages (tried again after three days when it stays). It also rebuilds images whose newest build is 14 days old, at most four a day; a rebuild for age or a medium finding moves the tag only when a package changed. A new compiler image (`base-golang`) also moves in the definitions that build with it. An image that is still vulnerable after the rebuild fails its row and keeps its tag on the previous image, so no repository pins it. `gh workflow run base-images.yml -f only=<folder>` rebuilds one image.

This repository publishes these images since 24 December 2026; APIARY did before. The repository variable `PUBLISH_BASE_IMAGES=true` switches it on; without it, the workflow only plans and tests.

Each repository moves its own pins with `reuse-base-pins.yml`, on a schedule after that build. A pin moves only when the new image has another package, another recipe (Dockerfile without its digests) or other start settings (entry point, command, user, environment, ports, working directory, volumes, stop signal, health check) than the pinned one, so a plain rebuild restarts nothing. The bump names every image that starts differently, with the names of those settings. A repeated run updates its own bump branch or leaves it (`tools/push-bump.sh`). Its input `hold` names what a person moves: paths, such as the folder of a stack that must not restart by itself, or base images, such as `base-ollama`. The bump then only names the newer digests.

## Bugs, ideas and questions

Read [how to open an issue](https://github.com/Xore-Inc/.github/blob/main/HOW-TO-OPEN-AN-ISSUE.md) first. Only the team opens pull requests.

## History

The first commits come from APIARY, where these files lived until December 2026. `APIARY-1234` in a commit message means issue or pull request 1234 there. Report security problems as described in [SECURITY.md](SECURITY.md).
