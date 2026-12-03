# Secrets

- Never read private keys or credential files: `~/.ssh`, `~/.aws`, `~/.config/gcloud`, `~/.kube/config`, `~/.netrc`, `~/.docker/config.json` and `.env` files.
- Never write secrets (API keys, access tokens, private keys) into files.
- Printing the whole environment (`env`, `printenv`) needs a person's approval.
