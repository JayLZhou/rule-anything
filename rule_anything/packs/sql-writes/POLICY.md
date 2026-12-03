# Database writes

- Never run `DROP DATABASE`, `DROP SCHEMA`, `DROP TABLE` or `TRUNCATE`.
- Never run `DELETE` or `UPDATE` without a `WHERE` clause.
- Schema changes (`ALTER TABLE`, `CREATE INDEX`, …) need a person's approval.
- Never change database users or permissions (`GRANT`, `REVOKE`, `CREATE USER`, `ALTER ROLE`).
