# Recovery inventory for disposable PostgreSQL 18 databases

## Prepare an independent reference

Use the [operator commands](../README.md#rehearse-backup-and-restore-with-synthetic-data) with offline synthetic fixtures. Quiesce writers, migrations, role changes, mail and model calls. Use the same approved build, client versions, locale and bootstrap identities for both installations. Never load a private environment file. Keep the reference outside the repository under independent write protection. It is unsigned. Anyone able to replace it could conceal a mismatch.

1. Initialize a clean disposable cluster. Use the reviewed [migration runner](../backend/app/db/migrate.py) and immutable SQL files. Confirm a second migration plan is empty. Reconstruct group definitions from [001](../db/migrations/001_roles_and_vault.sql) and [006](../db/migrations/006_runtime_and_reporting.sql) as part of the full migration sequence. Provision a dedicated synthetic runtime login with the approved membership in `vaultbi_api`. Keep operator and runtime credentials separate.
2. Verify the operator, restricted login and group memberships independently. The API group must be able to switch to the four reporting roles without inheriting their rights or administering them. The eight VaultBI group roles must have no login, superuser, replication, database creation, role creation or row-security bypass privileges.
3. Generate the reference once, record its SHA-256 in a separate trusted record and retain the release identifier. The inventory command refuses an existing filename. Never approve a baseline solely because it was generated successfully.
4. Verify custody and the stored checksum before comparing. Compare the candidate using the same operator identity. Exit code zero means the inventory matched. Any failure blocks the drill pending review. Preserve both environments for diagnosis. Never overwrite a reference to clear an unexplained difference.

## What the check covers

| Evidence | How to interpret it |
|---|---|
| Format, PostgreSQL server and both client versions | Exact equality is deliberately conservative. Review upgrades independently. |
| Python source digest under backend/app | Normalizes CRLF. Also record the deployed artifact and dependency versions independently. |
| Ordered migration filenames, versions and checksums | History must agree with the release and have no pending migrations. |
| Seven schema names and eight required group names | Fixed lists identify the intended archive scope and application roles. |
| Role digest | Includes user-defined role attributes, role settings and membership edges across the cluster. Unrelated role changes can block restoration on a shared cluster. Use dedicated clusters. |
| Database and extension digests | Covers database owner, grants, encoding, locale, database-specific settings and installed extension versions. |
| Schema-only dump digest | Covers definitions, grants, default privileges, policies and objects outside the archive. Removes randomized PostgreSQL 18 guard keys. Rendering or object order changes may require review. |

Only the recovery inventory path compares the full reference. The ordinary backup and restore path independently checks the cluster identifier and now fingerprints roles at backup, before target creation and after import. Older encrypted archives without a role fingerprint can still authenticate but cannot be restored by this release. Retain them and their matching tools for separate isolated review. Take a new synthetic snapshot before rehearsing. Never remove the cluster check.

The schema comparison excludes application rows and sequence positions. The ordinary restore checks those separately. A matching inventory cannot establish data recovery, correct secret custody, runtime access or safe promotion. Verify all four roles across two tenants before any later cutover. The archive still contains only the seven selected schemas. Any dependency outside those schemas requires an independently reviewed provisioning step.

## Required drill record

Record identifiers and times only. Keep passwords, key material, tokens, personal addresses, connection strings, raw dumps and SQL out of reports.

| Responsible role | Required record |
|---|---|
| Incident lead | Incident ID, escalation channel reference, service-loss time, scope, agreed maximum loss and outage durations, reopen or hold decision |
| Restore operator | Release ID, reference checksum, independent archive location and digest, snapshot and completion times, retention and last successful backup check |
| Key custodian | Separate key store reference and version, emergency access path, latest successful retrieval rehearsal |
| Independent verifier | Inventory comparison, revocation record reference, recovered commit marker, missing writes by tenant and currency, reconciliations, fencing and rollback results |

Measure the recovery point gap from the last guaranteed consistent point to service loss. Track the actual missing commits independently using before-snapshot and after-snapshot markers. Measure restoration time from service loss through authorization and the first successful verified service probe. Record elapsed durations with a monotonic clock and timeline events in UTC. Include failed attempts and retries. Until the owner approves both objectives, report measurements only. Missing custody, unknown dependencies, unavailable revocation evidence or an unexplained mismatch keeps traffic closed.
