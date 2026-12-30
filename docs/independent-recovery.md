# Independent recovery rehearsal

## Scope

The [test harness](../tests/independent_recovery.py) generates disposable PostgreSQL 18 clusters on IPv4 loopback. The [tests](../tests/phase1/test_independent_recovery.py) take no user connection strings, backup paths or keys. The normal [restore command](../backend/app/db/recovery.py) retains its same-cluster restriction. This drill runs on one host and exercises database-cluster loss. It cannot establish off-host durability, host recovery or safe application reopening.

## Run locally

Use a non-root account with the project's Python test dependencies, temporary space, and PostgreSQL 18 tools on PATH. Require native local initdb, pg_ctl, pg_dump and pg_restore executables. The Docker client wrappers for a different running cluster are unsuitable. Start in the project root in a clean shell without application credentials. No environment file is needed.

PowerShell

```powershell
$env:PYTHON_DOTENV_DISABLED = '1'
$env:APP_ENV = 'test'
$env:LLM_MODE = 'off'
$env:VAULTBI_INDEPENDENT_DRILL = '1'
try {
    python -m pytest tests/phase1/test_independent_recovery.py -q -s --tb=short
} finally {
    Remove-Item Env:VAULTBI_INDEPENDENT_DRILL
}
```

Linux and Codespaces

Run this separately from the Docker-based mock suite in a non-root shell with the project virtual environment active. The mock runner points its client wrappers at one container. Leave the independent drill flag unset for that runner. If the native PostgreSQL 18 tools are already installed in a version-specific directory such as `/usr/lib/postgresql/18/bin`, put that directory first on PATH for the following check. Stop if any tool is missing or a different major version.

```sh
for tool in initdb pg_ctl postgres pg_dump pg_restore; do
  command -v "$tool" && "$tool" --version
done
id -u
```

After confirming a nonzero user ID and all five versions, run the standalone suite from the repository root. It creates its own database credentials and does not require a running database service.

```sh
PYTHON_DOTENV_DISABLED=1 APP_ENV=test LLM_MODE=off VAULTBI_INDEPENDENT_DRILL=1 \
  python -m pytest tests/phase1/test_independent_recovery.py -q -s --tb=short
```

Require six passes. Without the opt-in flag the six tests skip. A skipped rehearsal supplies no recovery evidence. Avoid verbose local-variable dumps because test objects include temporary authentication material. Freeze the backend source tree and client versions from capture through the last retry. An edit during the drill changes the reference fingerprint.

## Sequence and expected results

1. Create a private temporary source with generated operator and runtime credentials, SCRAM authentication, a fresh data directory and no Unix socket. Apply the local migration set. Generate two synthetic workspaces, four roles per workspace, sessions, invitations, transaction data and balanced ledger postings. Keep the application and all providers disconnected.
2. Commit one USD 13.01 adjustment per workspace. Record a separate ledger summary by workspace and currency, and a compatibility reference. Take the encrypted snapshot. Commit another USD 17.03 adjustment per workspace, verify the exact change in credit totals and counts, then copy the archive outside the source directory. Verify the SHA-256 digest. Keep the key in memory.
3. Stop the source with a controlled fast shutdown. Require disappearance of its PID file and a refused loopback connection. Provision the destination from scratch with a separate directory, system identifier, port and newly generated passwords. Recreate shared roles in a bootstrap database using the full release migrations. Compare this clean installation against the recorded reference before allowing import.
4. Authenticate the pinned copy, check identities and roles, create a fresh randomly named database with zero ordinary connection slots and revoke public connection rights. Restore in a single transaction as the isolated operator. Compare row fingerprints, sequence states, ownership, grants, policy digests, roles, migrations and balanced ledger entries. Check the independent totals, pre-snapshot markers, absence of post-snapshot markers and denial of runtime connection. Verify the source is still offline.
5. Expect two missing post-snapshot adjustments totaling USD 34.06 on the credit side. The matching debit side is equal. These are intentional synthetic changes after the snapshot. Require zero unexplained differences. Repeat from entirely new clusters.
6. Exercise copy damage, wrong key, identity mismatch, incompatible bootstrap, normal-command rejection, membership loss, simulated interruption and insufficient storage at the import boundary, post-import mismatch, retry, missing grant, migration checksum drift and missing role. Check that failed imports leave no extra database and preserve the archive during the drill. Run catalog changes last because re-granting privileges can reorder the schema dump.

## Fourth test · Reconcile and switch local database traffic

Use `-k cutover` to isolate this check. The [operator safeguards](../backend/app/db/recovery_guard.py) and [drill coordinator](../tests/recovery_cutover.py) run only in this synthetic exercise. They do not change the behavior of an ordinary restore or start a live application.

1. Prepare eight continuing users and four additional accounts. After the snapshot, revoke an administrator's eligibility, remove a member, change a password and unlink a Google identity. Capture the final account fingerprints, financial records and the two-entry adjustment journal while the source is quiescent. Keep a separate fingerprint in the coordinator. Missing, stale or mismatched evidence must prevent release.
2. Confirm the expected cluster, zero ordinary connection limit, revoked runtime access and no other client sessions. While isolated, lock changed accounts for manual review. Revoke restored sessions, consume OTPs and role challenges, clear password recovery and administrator challenges, revoke invitations, expire pending and approved analyses, and clear turn leases. Advance membership revisions to invalidate obsolete mail retries while preserving attempt history. No delivery worker runs.
3. Replay only the captured adjustment entries and their postings. Require exact generated posting IDs, balanced entries and equality of financial row digests and sequence positions with the final source. Any failure keeps the target closed. Discard and rebuild a failed target because PostgreSQL sequences can advance across transaction rollback.
4. Temporarily allow only the synthetic runtime login while the peer is stopped. Close access after the probe. Reverse only after verifying that tracked data and permissions are unchanged. Stop the active server before starting its peer. Sanitize the original source before allowing a read probe. Repeat the handoff back to the recovered target.
5. Check 20 simultaneous reports over two restricted connections, clearing tenant context between requests. Verify settled amounts by workspace, date, currency and merchant tier. Apply the executive minimum of five merchants per bucket. Reject cross-workspace actor bindings and all four quarantined accounts. Exercise fresh regular sessions and require administrator password verification to stop before session issuance. Reject obsolete notification retries without invoking the sender.
6. After fresh session writes, require both stale approval and automatic reversal to fail. Leave the database fenced and the other server down. Reopening requires reconciliation and a new decision.

The evidence exists only in memory and the financial replay handles the known synthetic adjustments. A production drill needs durable independently controlled change history, operator approval, infrastructure-level fencing, reconciliation of all new writes and verified application routing.

## Fifth and sixth tests · Repeated failure and recovery

Use `-k resilience` for two independent cycles. Each creates a new pair of clusters, a new key and an encrypted archive. The tests use synthetic data and loopback connections throughout.

1. Require a committed quarantine receipt before routing or reversing. Verify incomplete account evidence, an inconsistent baseline and loss of the last eligible administrator all block release. Compare the inventory after rollback. Both the recovered database and original fallback use the same account changes between backup and outage.
2. Hold a competing PostgreSQL advisory lock. Confirm the second quarantine stops. Trigger two real statement timeouts after invalidating stale sessions and confirm both transactions roll back.
3. Interrupt after journal replay and before commit. Confirm that only the posting sequence has advanced. A second attempt must stop before consuming another ID. Leave the failed database inaccessible and rebuild into a different database from the original copy. Never rewind sequences on a failed target.
4. Change the runtime role connection limit and require rejection. Restore the original role setting. Commit the recovery receipt in the same transaction as the account changes and journal replay. Repeating quarantine must leave the inventory unchanged. The receipt is created only in the disposable rehearsal databases.
5. Hold one authorized route and attempt a restore, a reversal and two more routes concurrently. All four contenders must fail. Interrupt the active route, require the runtime login to lose access, and check the inventory before the next probe.
6. Commit a new USD 25.01 balanced adjustment per workspace. Reject both reversal and reopening with the old approval. Check that the full post-write inventory is unchanged, the peer is still offline, the copy digest is intact and no runtime clients remain connected.

The local coordinator acquires an exclusive directory in the shared temporary drill root for restore, route and reversal. The quarantine transaction also takes a PostgreSQL advisory lock. A crashed coordinator may leave a lock directory. Stop and inspect the generated servers before retiring the entire disposable fixture. Never remove a live operator's lock. These checks cover cooperating processes on one host. They cannot fence independent machines or resolve network partitions.

Cycle timing starts after source loss and destination bootstrap. It includes two restores, intentional failures, conflict probes and reconciliation. Database bytes measure the successfully rebuilt database at one point. Archive bytes measure the encrypted copy. These are separate from peak disk use and process memory. The cycle duration is not a service recovery objective.

## Interpretation and cleanup

The backup window starts immediately before backup and ends before shutdown. It bounds snapshot age for this quiesced test. Provisioning includes source shutdown, refusal checks and destination bootstrap. Restore-check timing includes inventory and reconciliation. The reported total ends at verified fenced database recovery. No service traffic is enabled. Neither business recovery objectives nor actual user-facing restoration time can be certified from these samples.

The source archive and separate copy exist only during the disposable exercise. Teardown stops generated servers and retires the private temporary directory, including synthetic archives and credentials. A hard process termination can bypass cleanup. Before manual intervention, verify the exact generated directory, port and postmaster PID. Never stop a shared service or delete other PostgreSQL data directories.

The reference and copy digest are trusted in-memory records for the current test. For operational recovery follow the [inventory checklist](recovery-inventory.md), establish independent custody and test off-host copies. Live routing, failback, service probes and reopening require a separate exercise.
