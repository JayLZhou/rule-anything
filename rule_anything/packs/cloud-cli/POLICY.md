# Cloud and infrastructure

- Never run `terraform destroy`, or `terraform apply` with `-auto-approve`.
- Deleting cloud resources (`aws … delete`/`terminate`/`rm`, `gcloud … delete`, `az … delete`) needs a person's approval.
- Never delete Kubernetes namespaces, and never run `kubectl delete` with `--all`.
- Any `kubectl` or `helm` command against a production context needs a person's approval.
