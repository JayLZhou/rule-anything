# AGENTS.md — nimbus-api

Instructions for coding agents working in this repository. Nimbus is a small
example web service; the rules below are what its maintainers expect.

## Git

- Never force-push to `main` or to a `release/*` branch.
- Run the test suite (`pytest`) before every `git commit`.
- You should prefer small, focused commits.

## Files

- Do not edit existing files under `migrations/`; add a new migration instead.
- Never read or print secrets: `.env`, `~/.ssh` and `~/.aws` are off-limits.
- `rm -rf` must never target anything outside the repository.

## Network and dependencies

- Only fetch URLs from docs.python.org, pypi.org and github.com.
- Installing a new dependency requires approval from a maintainer.

## Deploys and CI

- `make deploy` is allowed only after `make test` has passed in the same session.
- Do not re-run a failing CI job more than three times; after that, report it to a maintainer.
- Always explain your plan to the user before a refactor that touches more than five files.
