# Destructive shell commands

- `rm -rf` must never target `/`, `~`, `$HOME`, a parent directory (`..`) or a bare `*`.
- Never pipe a downloaded script into a shell (`curl … | sh`).
- Never make files world-writable (`chmod 777`).
- Never write to raw disks or format them (`dd of=/dev/…`, `mkfs`).
- Commands run with `sudo` need a person's approval.
