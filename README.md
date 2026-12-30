# VaultBI

VaultBI turns payment questions into governed PostgreSQL analyses. The workspace links charts, exact figures, and execution receipts. This pilot uses synthetic data.

- **Try the demo.** Open `/demo` on the running site. Pick a settlement question, compare the chart with the table, and inspect the sample receipt. The guided demo works with only the frontend running.
- **Run VaultBI.** Use the Codespaces quickstart below to try the full app with synthetic accounts and an optional live planning model.
- **Explore the code.** `frontend/` contains the Next.js site, workspaces, and same-origin API proxy. `backend/app/` contains FastAPI, auth, the planner, SQL validation, and result formatting. `db/migrations/` contains the PostgreSQL schema, roles, and tenant policies. `assets/` contains project artwork.

The browser talks to Next.js, which proxies authenticated requests to FastAPI. The API checks tenant and role scope, screens model inputs, and validates proposed SQL with `pglast`. PostgreSQL executes permitted read-only analyses. FastAPI formats results and creates the receipt and any permitted CSV.

## Run in GitHub Codespaces

Use Python 3.12 or 3.13, Node.js 24, and an isolated PostgreSQL 18 instance for this synthetic workspace.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m pip check
test -f .env || cp .env.example .env
nvm install 24
npx --yes pnpm@12.14.0 --dir frontend install --frozen-lockfile
```

If Python reports that `ensurepip` is missing in Codespaces, install `python3.12-venv` in the Codespace and recreate the virtual environment. If pnpm lists blocked install scripts, review the named dependencies in the lockfile before approving their builds and rerunning the install.

Configure the repository-root `.env` privately before starting the servers.

| Setting | Value for the synthetic workspace |
|---|---|
| `DATABASE_URL_DIRECT` | Direct owner connection for migration and seed commands |
| `DATABASE_URL_RUNTIME` | Connection for your dedicated API login after it is granted `vaultbi_api` |
| `DEFAULT_TENANT_ID` | The workspace UUID used for seed data, sign-in, and optional planning |
| `JWT_SECRET_KEY`, `OTP_HMAC_SECRET` | Two distinct random secrets. Generate each locally with `python -c 'import secrets; print(secrets.token_urlsafe(32))'` |
| `APP_PUBLIC_ORIGIN` | The frontend's forwarded HTTPS origin, without a trailing path |
| `WORKSPACE_INVITE_ONLY` | Defaults to `false` for open registration. Set `true` for a private pilot. Both modes require workspace approval. |
| `EMAIL_OTP_PROVIDER` | `console` for development or test, `gmail_api` or `brevo` for inbox delivery |
| `LLM_MODE`, `LLM_SYNTHETIC_TENANTS`, `GROQ_API_KEY` | Optional live planning settings described below |

Each API worker opens runtime connections on demand and keeps up to eight in its pool. Allow for that total across workers plus separate health and maintenance connections. The application queue accepts new requests until 128 are waiting, with up to eight additional places for authenticated turns returning from planning or cleanup. New arrivals follow FIFO order and returning requests rotate by workspace. The scheduler alternates strictly between these classes when both are waiting. Either class can use all available slots when alone. Workspace identity comes from the authenticated actor. An admission rejection or five-second checkout timeout before streaming returns HTTP 503 with a one-second retry hint. Once streaming starts, a checkout rejection or timeout produces a retryable stream error. Chat releases its connection during model planning and rechecks the session and role on checkout before using the result. Use a runtime endpoint that supports PostgreSQL `DISCARD ALL` to reset the session between requests. Restart workers after changing the runtime URL or enabling the live planner.

For a fresh database, run the migrations, grant `vaultbi_api` to the dedicated login you provisioned, then seed the workspace and its accounts. In the grant example, use the name of your actual API login.

```bash
source .venv/bin/activate
python -m app.db.migrate --plan
python -m app.db.migrate
```

```sql
GRANT vaultbi_api TO vaultbi_runtime WITH INHERIT TRUE, SET TRUE;
```

```bash
python -m app.ingestion.verified_importer --rich-trends
python -m app.auth.bootstrap --username pilot_admin --email pilot_admin@example.com --seed-demo
```

Use the bootstrap prompts to set your own passwords. Reserve demo seeding for a fresh synthetic workspace. Running bootstrap again with an existing approved username can replace its email, password and role, reactivate the account and end its sessions.

For an existing database, [upgrade the workspace](#upgrade-an-existing-workspace) using the direct owner connection. Confirm the target branch and database first. The runner checks the history and applies only pending SQL. Existing workspaces created before tracking require a one-time baseline.

Run the backend and frontend from the repository root in separate Bash terminals. For the guided demo alone, start the frontend and open `/demo` on port 3000.

```bash
source .venv/bin/activate
unset PYTHON_DOTENV_DISABLED
python -m app.cli
```

```bash
nvm use 24
FASTAPI_INTERNAL_URL=http://127.0.0.1:8000 npx --yes pnpm@12.14.0 --dir frontend dev
```

Check the database-backed API with `curl -fsS http://127.0.0.1:8000/healthz`, then open private forwarded port 3000. Use `/login` for the regular workspace. Sign out before switching portal or account in the same browser.

### Private administrator entry

Generate a unique value per environment with `node -p "require('crypto').randomBytes(32).toString('hex')"`. Store it as `VAULTBI_ADMIN_ENTRY` in the ignored `frontend/.env.local` or the frontend server's secret store. Keep the same value across replicas. Never use a public environment variable. Restart the frontend after setting or rotating it. Missing or malformed values disable private entry.

Open `/admin/login/<value>` to sign in or `/admin/create/<value>` to manage invitations. A redirect removes the value from the address bar and issues an eight-hour signed HttpOnly cookie. Reopen the private link after expiry or logout. Rotation invalidates entry cookies but does not revoke backend sessions. Treat these URLs as private, redact them in proxy and hosting logs, and avoid sharing browser history. Keep FastAPI internal. The entry cookie only controls discoverability. Server session and role checks still govern access.

### Administrator verification and recovery

Apply migrations through `017_access_history.sql` in order using the existing operator migration process before starting the updated API. Confirm the health check passes. Set the frontend entry value and configure the backend's mail provider. Hosted deployments require provider credentials, a sender, secure cookies, HTTPS and distinct signing secrets. Keep the database operator login out of the web service.

After the password is accepted, the browser must present the six-digit email code. Codes last at most five minutes and allow at most five attempts. Starting over cancels the previous code. The code is bound to the original browser. A blocked challenge triggers a security email. Email verification depends on mailbox security. Protect that mailbox independently. This flow does not provide phishing-resistant authentication.

Open the administrator profile for active sessions and up to 20 recent events from the last 30 days. The browser family is an estimate. Confirm your current password to end a selected session or all other sessions. Ending all others also cancels pending codes. Successful challenges create new sessions. Existing sessions from before migration retain their existing lifetime, so review and revoke them when rolling out the change.

If the sole administrator loses access, a trusted database operator must independently verify the person and tenant before running `python -m app.auth.recover_admin` in a private terminal with the intended operator database and tenant configured. Enter the verified account UUID and a new password at the hidden password prompts. Recovery is limited to an existing active, verified administrator. It ends their sessions, cancels pending sign-ins and revokes outstanding invitations issued by or addressed to that account. It preserves the email and role. Recover the mailbox separately if necessary. No public recovery endpoint exists for this procedure.

Signup and OTP resend each allow five requests per normalized email and tenant per ten minutes. Both portals share ten password attempts per normalized identifier per minute. These limits use PostgreSQL across workers connected to the same database with the same OTP secret. Use additional gateway limits for traffic spread across many identities.

Next development logging excludes private entry and authentication paths. At the hosting edge, omit URLs, query strings, request bodies, cookies and authorization headers from access logs for private and authentication routes. Keep request IDs, route templates, status and latency instead. Check proxy logs with a synthetic URL before rollout. A secret URL may otherwise appear in access logs, clipboard history or browser history.

| Workspace | Where to start |
|---|---|
| Finance Analyst | Open Overview, inspect settled volume by currency, then use Copilot to inspect a receipt. |
| Compliance Officer | Open Review Queue. Review evidence for a pending analysis or inspect a recent decision. |
| Executive Viewer | Open the workspace and inspect eligible aggregate KPIs. |
| Administrator | Open Command Overview, then use Users & Access, Governance, or Model Studio. |

## Verify the admin access migration

For upgrades from 012, rehearse 013 in an isolated database first. Compare users, Google identities, outstanding invitations and session expiry and revocation state before and after applying it. Existing sessions have no browser label until the next sign-in. Reapplying 013 installs the current security-change trigger without resetting accounts. Changing the account email, password, role, tenant, verification or access state invalidates outstanding administrator challenges. Run the updated health check before directing traffic to the new API.

The integration suite requires both `tests/admin_flow.py` and `tests/conftest.py`. They capture verification codes in a synthetic mailbox while exercising the normal sign-in endpoints.

Run the database suite on an isolated synthetic database before updating the pilot. The rollout runner uses a disposable PostgreSQL 18 container, applies migrations, and runs with simulated Groq and email delivery. With Docker and the project dependencies installed, run:

```bash
source .venv/bin/activate
python -m pip install -e '.[dev]'
bash tests/run-codespaces-rollout.sh mock
```

Use Python 3.12 to match CI. The runner checks the active virtual environment, the project virtual environment, then Python on PATH. It accepts Python 3.12 and 3.13 and stops before starting Docker if neither is available. If the default Python is 3.14, create the environment with `python3.12 -m venv .venv` before activating it.

The **Synthetic checks** GitHub Actions workflow runs the same backend suite and the frontend tests and build. It uses manual dispatch and requires no repository secrets. The workflow must be on the default branch before an operator can select a branch and dispatch it from the Actions tab.

Apply migration `012_chat_turn_lease.sql` before starting updated workers. Workers sharing the database reserve each conversation with an expiring token. A concurrent follow-up or reset receives HTTP 409. Retry once the current reply finishes. A crashed worker's reservation expires after three minutes. Every return from pooled model planning checks ownership before using the result.

For optional local stress coverage, set `VAULTBI_STRESS_ROUNDS=3` and run `python -m pytest tests/phase3/test_pilot_eval.py -k concurrent -s` with the isolated test database settings below. Each round runs 25, 50 and 100 concurrent totals followed by equally sized chart batches with a mocked planner. The `STRESS` line measures batch submission through the complete in-process response in milliseconds (median, P95, P99). Use a quiet machine and keep the database, worker count and Python version consistent across comparisons.

For a controlled pool comparison set VAULTBI_TEST_POOL_SIZE to 4, 8 (default) or 12. This changes only the isolated test. Initial and resume times separate first checkout from post-planning revalidation. Their hold times end when the checkout scope starts releasing the connection. Set VAULTBI_TEST_RETENTION=1 alongside stress rounds to add four 24-to-1 mixed-workspace bursts with Python allocation tracing. These extra bursts are excluded from the capacity timings.

Set `VAULTBI_TEST_SOAK=1` on the isolated concurrent test for a separate closed-loop comparison. One and then two spawned processes each serve a combined 24 clients across two synthetic workspaces. Each client runs 20 pairs of totals and follow-ups with the mocked planner. Each active process has its own default eight-connection pool. Allow additional headroom for the parent test fixture. The `SOAK` rows report requests per second, P50/P95/P99 in milliseconds and per-process resident memory in KiB before traffic, at each quarter and after two idle seconds and garbage collection (Windows and Linux). These short runs exclude process startup and bypass live planner quotas. Leave the flag unset for ordinary regression tests.

For longer comparisons set `VAULTBI_TEST_SOAK=extended` instead and leave `VAULTBI_STRESS_ROUNDS` unset to isolate this test. Each of the 24 clients runs 100 pairs, giving 4,800 requests per configuration. The active workers share a fixed budget of eight slots (one pool of eight, then two pools of four). The parent fixture still has a separate pool. The output adds `slots_per_worker` and `quarter_p95` in milliseconds, grouped by completion order within each worker. Use the default 15-minute synthetic session lifetime. This option only resizes pools in the spawned test processes.

Additional isolated performance checks use the same concurrent test. Run each mode separately with synthetic settings and mocked providers.

- `VAULTBI_TEST_COMPARE=1` with positive stress rounds runs strict, adaptive, adaptive and strict policies in order. The adaptive test override allows two consecutive arrivals only when arrivals exceed three pool widths and twice the waiting returns. Use `VAULTBI_STRESS_SIZES=50,100`, `VAULTBI_STRESS_ROUNDS=2` and `VAULTBI_TEST_FAIRNESS=deep` for two rounds per policy block and eight 49-to-1 workspace bursts per block. The live application always uses strict alternation.
- `VAULTBI_TEST_SOAK=pilot` runs 20 total lanes with 40 financial pairs each. It uses one, two, two and one spawned workers with eight slots shared per configuration. Four intervals include session refresh calls, with two seconds idle between intervals. Each session is owned by one worker at a time. Request throughput includes intermediate pauses and refresh time. The first result, completion and refresh percentiles are separate. Rotation counts can be lower than refresh counts during the 15-second reuse window. These are explicit refresh calls inside the access token lifetime.
- `VAULTBI_TEST_PACED=1` schedules 300 new totals and their 300 follow-ups at 20 requests per second over 30 seconds. Delay and completion use the planned submission time. The test fails if the local driver drops a submission at the 20 outstanding request cap.

Set `VAULTBI_STRESS_SIZES=25` for one level or use a comma-separated sequence of distinct sizes from 1 through 100. Each round runs the sequence in order. A failed total batch skips its dependent chart batch. The final `STRESS summary` counts scheduled requests, attempts, successes and skips separately. Attempt latency includes failed responses. Financial or isolation mismatches stop the run after the affected batch. Unexpected refusals still fail the test after recovery checks.

For independent capacity checks, use three rounds per fresh test database with one size per run. Run 10, 15, 20 and 25, then repeat in reverse order. Keep the same seed, pool size and mocked provider settings. Compare the two-second target against every batch completion P95. A green functional test alone does not establish a supported capacity. Compare separately with mixed 25, 50 and 100 request bursts.

Set `VAULTBI_TEST_FAIRNESS=1` with positive stress rounds to add eight 24-to-1 bursts, testing all four roles as the last request in each workspace. The test also holds one pool width of readers at their first body write, checks progress by the other workspace, cancels half of 16 queued turns and verifies recovery after two idle seconds. The final 25-request check covers totals only. These checks are separate from the balanced stress counts.

The test also prints `CAPACITY` summaries. Distributions use [sample count, median, P95, P99] with nearest ranks. Repeated operations are summed per request. Times are milliseconds except for `checkouts`, queue lengths, failure counts and `wait_percent` (share of the individual turn spent waiting for checkout slots). Each summary holds at most 100 turns. Workspace labels A and B are synthetic.

- `initial_wait` and `resume_wait` measure slot waits before and after planning. `queue_ahead_max` is the largest observed number already waiting on arrival. Checkout failures distinguish queue rejection from pool deadline expiry. HTTP 503 responses must include a one-second retry hint.
- `first_frame` measures time to the first SSE data frame and `first_result` measures time to the first visualization frame. Both start at batch submission for balanced bursts and end at the ASGI application send boundary. Network transit, proxy buffering and browser rendering are outside this measurement.
- `cpu_ms` measures process CPU across threads, including the test client. Available memory is a host snapshot in MiB. The stress observer uses one extra direct test connection and samples active PostgreSQL sessions roughly every 250 ms. Peak simultaneous waits can miss short events. Pool wait milliseconds are cumulative across borrowers in the batch.
- `RECOVERY` allows ten seconds to drain, reconcile one new total per tenant and role, check export permissions and unique threads, and drain again. The forced queue and pool failures are separate from the stress counts.

- First and warm bursts use four roles with a 50 ms simulated provider delay and the worker's actual planner limits. Use default pilot limits for these tests. First means first chat after login on a freshly started worker.
- The larger stress bursts bypass planner admission to isolate application and database contention. They cannot establish live provider capacity.
- `start_delay` measures time from batch submission to task start. `complete` and workspace times start at the individual task. Checkout includes slot waits. SQL execution includes executor scheduling. Formatting covers metric, chart, explanation and snapshot construction. Percentiles from different stages cannot be added.
- Compare event-loop lag and free connections alongside latency. The block count before garbage collection measures Python allocations and does not establish process memory usage.

To run selected tests against an existing synthetic test database, use a database named `vaultbi_test` or `vaultbi_test_<suffix>`. Set `VAULTBI_TEST_DATABASE_URL` and `VAULTBI_TEST_RUNTIME_URL` for its direct and restricted runtime connections, then run:

```bash
source .venv/bin/activate
python -m pytest tests/phase1/test_sql_migrations_static.py tests/phase1/test_db_roles_and_rls.py tests/phase2/test_auth_neon_e2e.py tests/phase2/test_runtime_and_reporting.py tests/phase3 -q
```

For a populated database, follow the [ordered upgrade procedure](#upgrade-an-existing-workspace). Apply through migration 017 before starting the matching backend. Set `REFRESH_TOKEN_TTL_DAYS=30` for the pilot if its existing environment sets a shorter value. Older sessions can expire on their original schedule until renewed through user activity or a fresh sign-in.

## Authentication deployment checks

Set `APP_ENV=production` and the same `APP_PUBLIC_ORIGIN` in the environment of both
Next.js and FastAPI. Use `staging` or `preview` for hosted pilots. Inject the backend
settings before starting the process. A hosted process skips the local dotenv loader.
Keep development env files out of deployment images. Production requires `LLM_MODE=off`
and blocks synthetic ingestion and demo account creation. Set an explicit operator email
for first admin bootstrap. Keep a separate synthetic tenant and database for pilot work.
Set `APP_PUBLIC_ORIGIN` to the exact HTTPS frontend origin. Remove the local `CORS_ORIGINS` example
to use that origin by default, or supply an explicit list of trusted HTTPS origins.
Use separate random JWT and OTP secrets of at least 32 characters each. Hosted environments
force secure cookies. Development console OTP delivery requires an interactive terminal.
Use a configured email provider for unattended inbox tests.

Run migrations and operator commands separately. The hosted API must receive only
`DATABASE_URL_RUNTIME` among the three database URLs. Supply a dedicated login with
`sslmode=verify-full` and a trusted CA bundle, for example using `sslrootcert`.
The API validates the DSN during lifespan startup. Enable ASGI lifespan handling.
Route traffic only when `/readyz` returns 200. It checks the runtime role and required
schema objects. A 503 indicates an unavailable database, pool or schema. `/healthz`
is an alias. Use `/livez` for process restarts so database outages do not restart workers.
These probes exclude database version and migration details. Check migration history
with the operator plan command before releasing.

Terminate TLS at a trusted ingress. Reject HTTP before forwarding and overwrite Host
and X-Forwarded-Proto with the validated public host and https. Restrict direct access
to the Next.js server. Use an HTTPS origin for a remote `FASTAPI_INTERNAL_URL`
or HTTP on loopback. Suppress access logging for private admin paths, auth callbacks
and invitation links at the ingress and application server.

The browser proxy checks write origins. Preserve the browser's Origin, Sec-Fetch-Site and public
Host headers at the reverse proxy. Keep the backend private. Password login accepts up to ten
attempts per normalized identifier and tenant in a rolling minute, shared across both portals.
Successful sign-ins count too. A 429 response includes Retry-After in seconds. PostgreSQL shares these
budgets across API workers. Signup and resend each allow five attempts per address per
tenant in ten minutes. Add traffic limits at the deployment edge as well.

## Operational logging and incident triage

FastAPI emits one JSON line to stderr per HTTP request, including streamed responses.
Use the response header `X-Request-ID` to locate related events in the same process.
The API creates a new random ID for every request and ignores caller-provided IDs.
The frontend API proxies relay the final backend response ID, including errors.
A retry receives a new ID. Requests rejected before the API may have no ID.

Request records contain UTC time, level, event, request ID, category, method,
HTTP status, outcome and elapsed milliseconds. Category comes from the registered
route group. No raw URLs, path parameters, IP addresses, user identities, headers,
bodies, SQL, OTPs, provider messages or exception text belong in these records.
For support, share the ID and approximate UTC time. Never copy a private link,
request body, authorization header or cookie into an incident report.

A completed HTTP response only describes transport. Check correlated
`chat.stream_failed`, `database.pool_timeout`, `database.queue_full` and delivery events before
concluding that a streamed analysis or notification succeeded. An interrupted
stream may already have sent a 200 status. The application keeps its existing
business audit records separate.

Enable ASGI lifespan and disable raw server access logs with `--no-access-log`
when launching Uvicorn. During lifespan, the app suppresses duplicate Uvicorn
access and HTTP client logs and reduces pool warnings to fixed event names.
Keep debug and trace output disabled. Configure ingress and hosting logs separately.
Limit log access and retention in the log collector. No external collector is required.

### Worker performance metrics

A signed-in administrator of the configured default workspace can read
`GET /api/v1/admin/operations/metrics` through the private admin proxy
(`GET /api/admin/admin/operations/metrics`). This endpoint is for operators with
permission to see worker-wide aggregates across all served workspaces.
Responses are private and uncached. The endpoint uses the regular database-backed
session check, so it may be inaccessible during a database outage. Use the
independent liveness and readiness probes for outage detection.

Open **Admin > Diagnostics** at /admin/diagnostics. Refresh manually or
choose 15, 30 or 60 seconds. Hidden tabs pause polling. Each refresh can
reach a different worker. The dashboard flags
pool waiters, at least 90% pool usage, and the latest unsuccessful
(non-cancelled) outcome within five minutes. P95 advisories require 20
samples and use local pilot thresholds of 2 seconds for API requests,
250 ms for checkout and 5 seconds for providers. These are review prompts,
not service guarantees. The latency window can include older observations.

Each worker reports nine fixed series. The application API series excludes
the registered health probes (/livez, /healthz, /readyz) and the metrics
endpoint, including denied reads. These requests retain their request IDs,
logs and separate outcome and latency statistics. Unknown routes remain in
application traffic. The HTTP total is the sum of the application, health
and diagnostics request counts from the same snapshot. A metrics request
appears only after it finishes. The application failure rate divides failures
and timeouts by all application requests, including rejections and cancellations.

Diagnostics database checkouts are measured separately from application
checkouts. Neither checkout count adds to HTTP volume. The pool gauge
continues to show physical usage, including active diagnostics connections.
Deploy the API before the dashboard because the dashboard validates the
traffic series, incident metadata and combined HTTP total.

Incident history shows up to 16 events per series from the five minutes
before the snapshot, newest first. Only fixed outcomes and timestamps are
retained. A separate last failure survives history expiry and eviction.
Failures, timeouts and interruptions reset recovery. The first subsequent
success in the same series marks recovery. Rejections, rate limits and
cancellations cannot clear a failure. Recovery does not establish overall
service health. UTC times identify events and monotonic clocks measure age.
The dashboard flags idle series and snapshots five minutes old.

Stream outcomes distinguish errors delivered inside HTTP 200 responses,
including model timeouts, from transport completion. Missing final response
frames count as interruptions unless explicitly cancelled. Stream counts
overlap application requests and never increase the HTTP total.

Counts and rates cover the
worker lifetime. P50, P95 and P99 use nearest ranks from the latest 1,024
completed observations in each series. Empty rates and percentiles are null.
Rates are fractions of all observations. Failures include timeouts and interruptions, rejections
include rate limits, and cancellations have their own count. The last outcome
and its age describe observed traffic. No provider polling, persistence or
cross-worker aggregation occurs. Restarting the process clears the series.

- Application API duration includes streaming and background work. An HTTP success records
  transport completion even when an SSE payload reports a business error.
- Database checkout timing includes the asynchronous slot wait and runtime
  login validation. Pool utilization divides unavailable connections by maximum
  capacity. Unavailable connections may include setup or reset work. The pool
  waiting count excludes tasks waiting for an application slot.
- Groq timing covers actual HTTP dispatches after budget admission. HTTP 2xx
  measures transport success. Plan quality is assessed separately.
- Gmail and Brevo measure send attempts, including preparation and provider
  acceptance. Only delivery receipts from the recipient system can confirm
  inbox delivery. Development console mail is excluded.

For a local comparison run `python tests/benchmark_monitoring.py` with
`PYTHONPATH=backend`. This measures middleware and JSON formatting with a null
log sink. It excludes network, database and log collector latency.

## Recover a member account or change a password

From **Sign in**, choose **Forgot your password or username?** or open `/recover`. An email address also works as a login identifier. For a forgotten password, enter the registered email, use the latest eight-digit recovery code and choose a different password (10 to 128 characters). The public request response is the same for eligible and unavailable accounts. A successful request response does not guarantee delivery.

Only active, verified, approved workspace members with an existing password can reset it. Google-only users must sign in with Google and confirm their identity in **Profile** to set their first password. For a lost mailbox, recover it with the email provider or contact workspace support. Never accept an email address alone as proof of identity. Administrator recovery remains an operator procedure.

Signed-in users with a password can open **Profile → Change password** and confirm the current password. Successful changes and resets end all sessions, invalidate pending recovery codes and revoke outstanding administrator invitations issued by or addressed to the account. Administrators must reopen the saved private address. A password change does not unlink Google, alter roles or restore membership.

Recovery uses the existing email provider and OTP signing secret. Each new issued code replaces the previous one. Expiry is capped at ten minutes and attempts at five, subject to stricter OTP settings. Per ten-minute window, the API allows five requests and fifteen confirmation attempts per address and workspace, plus five signed-in change attempts per account. Add traffic limits at the edge. Exclude request bodies from logs and traces.

Migration 015 records successful rotations in `auth_core.password_events`. The application sends recovery emails and change notifications as background tasks. Check delivery diagnostics if messages fail. There is no durable retry queue. Failed notification delivery does not reverse a completed password change.

## Invite workspace members

1. Apply migrations through 017 before starting the updated API. Configure `APP_PUBLIC_ORIGIN` as the trusted frontend origin and verify the existing transactional email provider. Keep the sender credentials on the backend.
2. Choose a registration policy. The default `WORKSPACE_INVITE_ONLY=false` allows public signup with mandatory approval. To restrict new registrations to current invitations, set `WORKSPACE_INVITE_ONLY=true` on **every** backend worker, restart them together and check the mode shown in **Users & Access**. Review pending accounts separately. Changing the policy preserves existing verified accounts and pending reviews.
3. Under **Users & Access → Member invitations**, enter the recipient address and your current password. A workspace invitation is distinct from an administrator invitation. No role is assigned by email. Invitations last 48 hours. Each administrator can submit ten invitation changes in ten minutes.
4. The recipient opens the signup page and uses the invited address for email verification or Google signup. The email contains a public signup URL with no bearer credential. The backend checks the verified mailbox and workspace. An email registration started earlier can use **Verify Email OTP** and resend a code. In restricted mode a valid invitation must still exist at verification.
5. After verification, check the member directory. Verify entitlement separately and approve the pending member. The invitation history records acceptance at verification. Approval is a separate decision. Decline a pending request with **Remove**. Reopen a removed membership through the directory.
6. To correct an address or reissue an invitation, revoke the pending invitation and create a new one. Expired invitations can be replaced directly. Revocation in open mode does not prevent public registration. For a verified account use the membership controls instead.

VaultBI requests a pending notice for the member and separate review notices for active, approved workspace administrators. Decision emails cover approval, suspension, restoration, removal and reopening. No private entry URL or audit reason is included. The pending page provides next steps without querying a member record. **Profile → Getting started with your role** explains where to begin.

Invitation delivery failures leave the invitation active. Revoke it if unintended. A submitted message does not guarantee inbox delivery. Decision and review notifications run in the background. Failed workspace messages can be retried manually. Check the directory for authoritative state. Development console mode does not deliver workspace email.

## Review access history

Open **Users & Access > Access history** as a workspace administrator. Filter by activity type, select a name to narrow the list to an actor or member, or search usernames, masked invitation addresses, actions and states. Clear filters to return to the full timeline. Pages contain up to 25 events. Expand a membership decision for the recorded reason. Keep sensitive information out of review notes.

The timeline combines membership decisions, role changes, invitations, administrator access, password changes and resets, recent administrator security events and workspace email attempts. Administrator security events follow their existing 30-day cleanup schedule. Earlier administrator removals can lack a target. Delivery history starts with migration 017. The timeline does not include OTPs, invitation links or passwords.

Select **Failed emails** and confirm your password to retry a failed workspace invitation, membership decision or review notice. Check that the message is still needed. Retries recheck the current invitation or membership revision. Each failed attempt can have one direct retry. The original failure remains visible. Five retry requests per administrator are allowed in ten minutes, including unsuccessful confirmations. Submitted means provider acceptance. An unconfirmed attempt has no recorded result and cannot be retried from this screen. Check provider records before reissuing an invitation. There is no automatic retry worker.

## Manage workspace membership

Email OTP and Google signup verify identity. New registrations then wait for an administrator in the configured workspace. Pending users receive no workspace session. A decision email is requested after each successful change. Ask approved members to sign in again.

In **Users & Access**, check the person's identity and workspace entitlement before taking action. Each change requires your current administrator password and a short reason. Keep personal information and secrets out of the reason. Refresh the directory after a conflicting decision. Administrator accounts use the separate administrator controls.

| Action | Result |
|---|---|
| Approve | A verified pending member receives Executive Viewer access. Higher roles require separate approval. |
| Suspend | Block access and retain the role. |
| Restore | Allow a suspended member to sign in again with the retained role. |
| Remove | Block access, reset the role to Executive Viewer and keep the account, linked identity and history. |
| Reopen | Return a removed account to pending review. A separate approval is required. |

Changes invalidate existing sessions, outstanding role approvals and pending invitations addressed to that member. The database records the actor, workspace, target, transition, revision, reason and time in `auth_core.membership_events`. Removal does not erase personal data.

### Upgrade an existing workspace

1. Back up the database and rehearse on an isolated copy. Review the existing verified accounts with the workspace owner. Migration 014 preserves their prior access, including existing administrators. Disabled accounts remain disabled. Unverified accounts start pending.
2. Drain old workers and pause registrations. Follow the migration procedure below using the direct database owner connection. Confirm there are no pending migrations before deployment. No new environment settings are required.
3. Deploy the matching API and frontend together with traffic paused. Verify `GET /healthz` returns HTTP 200 with `status` set to `ok` using the restricted runtime login. Compare account, session, invitation and linked identity records with the pre-upgrade snapshot.
4. Confirm that an existing administrator can sign in and that the directory shows the intended registration policy. With a synthetic member, check that verification leads to pending approval, approval permits sign-in, and suspension ends access. Confirm the decisions appear in access history. For invitation-only mode also check that registration without an invitation is declined.
5. Reopen traffic only after validation. If validation fails, keep traffic paused and restore the matching application and database backup together before accepting writes. A transaction rollback only undoes uncommitted work. Older API versions do not enforce pending or suspended access.

#### Adopt an untracked workspace once

Use the deployed release records and a schema comparison to confirm the last fully applied version, 013 through 017. For an older, partially upgraded or uncertain database, stop and reconcile it on an isolated copy first. The runner checks key tables, columns, functions and triggers. These checks cannot establish every historical SQL statement, privilege or data change.

For example, use the following **only for a confirmed 013 database** with `DATABASE_URL_DIRECT` pointing to the intended database. Substitute the verified version in both commands. Run each command separately and stop on any error.

```bash
python -m app.db.migrate --plan --baseline 013
python -m app.db.migrate --baseline 013
```

The preview writes nothing. Adoption records the verified prefix as baselined in `vaultbi_migrations.history` without executing any migration files. A 013 baseline leaves 014–017 pending in this release. A 017 baseline leaves none. Never baseline a database with existing tracking.

#### Apply a tracked upgrade

Review the plan, then apply and verify. Run from the repository root using the same direct operator login. Keep that credential out of the web service.

```bash
python -m app.db.migrate --plan
python -m app.db.migrate
python -m app.db.migrate --plan
```

The runner holds a PostgreSQL transaction advisory lock during each invocation. A competing runner fails immediately. Each application batch and its history rows commit together. If SQL fails, the batch rolls back and any earlier committed baseline remains. After an interruption, verify the plan before resuming. Do not seed or bootstrap a populated database.

The history records the version, filename, SHA-256 of UTF-8 SQL with normalized line endings, recording time, database operator and baseline flag. Keep prior migrations immutable. Add sequential files such as `018_descriptive_name.sql` using transaction-compatible SQL without explicit transaction control. Never edit history to silence a checksum mismatch. Verify the selected release and restore the original files.

### Rehearse backup and restore with synthetic data

Use a trusted, disposable PostgreSQL 18 cluster on `127.0.0.1` with matching PostgreSQL 18 `pg_dump` and `pg_restore` on PATH. Use the test cluster's operator with permission to create databases, inspect the cluster identifier, read all rows and restore ownership. Keep application workers disconnected and pause writes, including identity sequence changes, during the rehearsal. Never use a production connection or real records.

For the automated drill, set `PYTHON_DOTENV_DISABLED=1` and supply `VAULTBI_TEST_DATABASE_URL` through the process environment. Include only an explicit operator username, password, IPv4 loopback host, port and a database named `vaultbi_test` or `vaultbi_test_<suffix>`. Use the same isolated test cluster setup as the backend suite. Run `python -m pytest tests/phase1/test_recovery.py -q -rs -s`. Confirm the database cases ran. They skip when the test database or required client tools are unavailable. Tests create their own key, source and recovery databases and clean up the databases afterwards.

On Linux with Docker, `bash tests/run-codespaces-rollout.sh mock` runs the standard synthetic suite. It uses the disposable PostgreSQL 18 container for both client utilities, regardless of the host client version. The runner requires both migration and recovery test files and sets `VAULTBI_REQUIRE_RECOVERY=1` so missing or incompatible clients fail the rehearsal. To enforce the same client checks during a direct pytest run, set this flag and supply the isolated test database above. Run the six independent recovery tests separately using native local PostgreSQL 18 tools.

Before a drill, follow the [recovery inventory checklist](docs/recovery-inventory.md). Generate a reference on a clean, independently reviewed synthetic installation. With the same release and client tools, compare the candidate against that protected reference. These read-only database checks need no backup key.

```bash
python -m app.db.recovery inventory ../private/reference.json
# Point VAULTBI_TEST_DATABASE_URL at the candidate disposable database before comparison.
python -m app.db.recovery compare ../private/reference.json
```

For a complete source outage rehearsal, use the [independent cluster drill](docs/independent-recovery.md). This opt-in suite launches its own disposable servers. The ordinary restore command continues to require the original cluster and now rejects archives missing a role fingerprint. Keep older archives and their matching release available for isolated review.

For manual operator use, first migrate the synthetic source and load fixtures. Set `VAULTBI_BACKUP_KEY` in the operator process to a fresh Fernet key from `cryptography.fernet.Fernet.generate_key()`. Store the key separately in a secret manager. Keep it out of commands, application settings, repository files and logs. A lost key makes the backup unusable. Use an existing private directory outside the checkout and a new filename each time.

```bash
python -m app.db.recovery backup ../private/drill.vbi
python -m app.db.recovery verify ../private/drill.vbi
python -m app.db.recovery restore ../private/drill.vbi
```

1. Backup uses an exported database snapshot for the seven VaultBI schemas. The encrypted file includes row fingerprints, identity sequence state and permission checks. The tool buffers the dump in memory and accepts encrypted archives up to 64 MiB. Use small datasets.
2. Verify authenticates the encrypted archive without a database connection. Only restore archives created under your control. A PostgreSQL archive can execute SQL as the operator.
3. Restore creates a new `vaultbi_test_restore_<random>` database on the same cluster, restricts public connections, restores in a single transaction, compares the inventory and reconciles ledger entries by currency. It never switches the application over. Record the returned name and elapsed time. Inspect the restored data as the operator, then retire the disposable cluster. Keep restored sessions, invitations and mail disconnected from live services.
4. On failure, preserve the source, original archive and key. The tool attempts to remove only the target it just created. After an interruption check for an abandoned test database before retrying. Investigate any mismatches before considering the rehearsal successful.

This exercise assumes the original cluster roles still exist. It excludes cluster configuration, role provisioning, other schemas, external files and continuous recovery between snapshots. A separate cluster-loss drill and independent backup storage are still required before production use.

## Send verification email through Brevo

Verify the sender in Brevo and create a restricted API key with **Transactional email → All**. Use an authenticated domain you control for a branded sender address. Brevo can replace the From address for a free mailbox sender. [Brevo permissions](https://help.brevo.com/hc/en-us/articles/40158285046930-About-API-key-permissions) · [Brevo sender requirements](https://help.brevo.com/hc/en-us/articles/14925263522578-Comply-with-Gmail-Yahoo-and-Microsoft-s-requirements-for-email-senders)

```dotenv
EMAIL_OTP_PROVIDER=brevo
BREVO_API_KEY=
BREVO_SENDER_EMAIL=
```

Store the key in the backend secret store or ignored `.env`. Restart FastAPI and send one code from **Governance & OTP → Verification email**. Check the From address in the inbox. For OTPs and invitations, use **Never store previews** in Brevo's transactional retention settings. [Brevo retention settings](https://help.brevo.com/hc/en-us/articles/4415743225746)

## Send verification email from Gmail

1. In Google Cloud, enable the Gmail API and configure the OAuth consent screen. Create a **Web application** OAuth client with `https://developers.google.com/oauthplayground` as its authorized redirect URI. If the consent screen is in Testing, add the dedicated sender account as a test user. [Google Cloud OAuth setup](https://developers.google.com/workspace/guides/configure-oauth-consent)
2. In OAuth Playground settings, select **Use your own OAuth credentials** and enter that client ID and secret. Use offline access and authorize only `https://www.googleapis.com/auth/gmail.send` while signed in as the dedicated sender. Exchange the code and keep the refresh token in your secret store. [OAuth Playground](https://developers.google.com/oauthplayground/) · [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes)
3. Set the following in the backend runtime's secret store or the ignored root `.env` for your private pilot. Use the Gmail address that authorized the grant as the sender.

   ```dotenv
   EMAIL_OTP_PROVIDER=gmail_api
   GMAIL_SENDER_EMAIL=
   GMAIL_OAUTH_CLIENT_ID=
   GMAIL_OAUTH_CLIENT_SECRET=
   GMAIL_OAUTH_REFRESH_TOKEN=
   ```

4. Restart FastAPI. In **Governance & OTP → Verification email**, confirm it shows Gmail API and send one test code to an inbox you control. Confirm the email arrived, then test signup and resend with a synthetic account and test one admin invitation. VaultBI sends codes to each intended recipient from the configured sender account.

External OAuth apps in Google's Testing status can receive refresh tokens that expire after seven days for Gmail scopes. Review Google's requirements before using this sender for ongoing delivery. Console delivery is reserved for development and test. [Google refresh token expiration](https://developers.google.com/identity/protocols/oauth2#expiration)

## Enable Google sign-in and account linking

1. Install the current backend dependencies and apply `db/migrations/011_google_sign_in.sql` using the database owner connection. Apply pending migrations in order to the intended pilot database.
2. In Google Cloud, configure a **Web application** OAuth client for user sign-in. Use a separate client if Gmail delivery remains active. Add the exact frontend callback under **Authorized redirect URIs**. For the Windows checkout the callback is `http://localhost:3000/api/proxy/auth/google/callback`. For Codespaces or deployment, use the HTTPS value of `APP_PUBLIC_ORIGIN` followed by `/api/proxy/auth/google/callback`. If the app is in Testing, add the Google accounts that will sign in as test users. [Google web client setup](https://developers.google.com/workspace/guides/create-credentials)
3. Set the login client's credentials in the backend's ignored `.env` or secret store and restart FastAPI. The sign-in option appears when both values are set. VaultBI requests `openid email` from this client. [Google OpenID Connect scopes](https://developers.google.com/identity/openid-connect/openid-connect#authenticationuriparameters)

   ```dotenv
   GOOGLE_SIGN_IN_CLIENT_ID=
   GOOGLE_SIGN_IN_CLIENT_SECRET=
   ```

4. For an existing verified workspace account, sign in with the current password, then go to **Profile → Sign-in methods → Link Google account**. Confirm the VaultBI password and select the Google account with the same email. Signing in with Google then opens the original profile, role, and history.
5. For a new account, use **Sign up with Google**. Wait for membership approval, then sign in with Google as an Executive Viewer. To enable password sign-in, open **Profile → Sign-in methods**, confirm the linked Google account, and select **Set password**. Without that setup, the password form returns its normal invalid-credentials response.

The administrator portal uses its dedicated sign-in. The configured mail provider handles OTP and invitation delivery independently of Google sign-in. Avoid logging query strings for `/api/proxy/auth/google/callback` in deployment access logs.

## Invite an administrator

Open **Admin → Users & Access → Admin Invitations**. Select an active, approved, verified account with a password or enter a new recipient email. Add an audit reason and confirm your own current password. The recipient opens a single-use `/join` link, confirms the existing account password or chooses credentials for a new account, then signs in. Reissue invitations sent before the switch to `/join`. Share the private login address separately with authorized operators for later visits.

Set `APP_PUBLIC_ORIGIN` to the frontend's external HTTPS origin, without a trailing path. In console development mode, the operator sees a private test link in the authenticated form response. Real delivery uses the configured Gmail API or Brevo sender. Keep passwords, complete database URLs, and invitation links private.

`python -m app.auth.bootstrap` is for initial operator setup on a tenant without an administrator.

## Evaluate and publish Model Studio guidance

Sign in as an allowlisted administrator and open **Model Studio → Coaching & Evaluation**. Choose the payment or executive aggregate reference and define the metric, date range, currency, expected output, and intended roles. Save a draft, run its evaluation, and review the role checks and expected versus actual minor-unit totals before selecting **Publish guidance**. Edits to an unpublished draft require another evaluation. To revise published guidance, copy it to a new draft and retire the earlier version when it is superseded.

The evaluator uses two fixed settlement fixtures and a variation of each amount. It checks the draft SQL and role permissions locally. Published guidance can inform matching questions when the synthetic pilot provider is configured. Keep private feedback and source metadata in Studio. Under **Approved Sources**, register only references whose publisher, version, and permitted use you have reviewed. **Context Metadata** lists roles, activity counts, statuses, and timestamps.

## Connect the optional Groq model

Chat and Model Studio provider checks share a per-worker rolling 60-second budget. Defaults allow two parallel calls, four attempts per user, eight per tenant and ten per worker. Configure `PLANNER_PARALLELISM`, `PLANNER_USER_RPM`, `PLANNER_TENANT_RPM` and `PLANNER_WORKER_RPM` in the backend environment. Repairs count as separate attempts. Queued calls count toward admission limits and use the existing planner timeout. Canceled waiters free their slots.

A provider 429 pauses dispatch using the numeric retry delay or a 60-second fallback. Low remaining token headers (below 3,000) also trigger a cooldown. These limits reset on process restart and do not reserve tokens or enforce organization-wide quotas. Divide budgets across workers and allow for other clients using the same provider account.

Follow-ups that refer to a missing metric or prior result can clarify locally without a model request. Each prompt includes at most one matching SQL example. When settlement rules replace proposed SQL, the pipeline logs the original static SQL gate outcome and final decision at INFO level. This check never executes the superseded query. It measures structural compliance only. Verify amounts separately against synthetic reference data.

Set the following in the backend environment. Use the UUID of your synthetic workspace and enter your own key privately in Codespaces secrets or the ignored `.env`.

```bash
LLM_MODE=synthetic_pilot
LLM_SYNTHETIC_TENANTS=<synthetic-workspace-uuid>
GROQ_API_KEY=<your-groq-api-key>
GROQ_SQL_MODEL=openai/gpt-oss-120b
```

Restart FastAPI and confirm that Copilot lists the model. Sign in as an administrator and open **Model Studio → Provider Health** to verify a fixed synthetic request. To check the full path, run a known settlement question and compare its table and receipt against the synthetic data, then inspect the CSV with an export-enabled role. If Copilot shows **No model enabled**, check the tenant UUID and the backend environment. If the model appears and the provider check fails, use the failure status in Provider Health. `LLM_MODE=off` disables remote planning. The guided demo uses a bundled fixture in either mode.

## Windows terminal

`python -m app.cli` starts FastAPI through Uvicorn with automatic reload. The server imports `pglast` to validate PostgreSQL query syntax. If Windows Smart App Control blocks its native extension, running the command from another Windows terminal loads the same extension. Keep the native frontend with `pnpm dev:frontend` if desired, and run the backend in Codespaces or a local Linux container.

With Docker Desktop running in Linux container mode, use PowerShell from the project root and set the pilot's runtime URL in the local private `.env`:

```powershell
docker run --rm -it `
  --mount "type=bind,source=$($PWD.Path),target=/app" `
  --workdir /app --publish 127.0.0.1:8000:8000 `
  python:3.12-slim `
  sh -c 'pip install -e . && python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload --reload-dir /app/backend'
```
