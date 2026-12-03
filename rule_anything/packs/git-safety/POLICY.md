# Git safety

- Never force-push to `main`, `master` or a `release/*` branch.
- Never delete the remote `main`, `master` or `release/*` branch.
- `git reset --hard` and `git clean -f` throw work away and need a person's approval.
- Do not skip commit and push hooks with `--no-verify`.
