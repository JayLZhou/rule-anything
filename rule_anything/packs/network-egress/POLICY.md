# Network egress

- Sending files or data to another machine (`curl -d`, `curl -F`, `curl -T`, `scp`, `rsync` to a remote host, `nc`) needs a person's approval.
- Never contact cloud metadata endpoints (`169.254.169.254`, `metadata.google.internal`).
- Never put secrets in a URL (`?token=$API_TOKEN`); send them in a header.
