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
python -m pip install -e .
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
| `EMAIL_OTP_PROVIDER` | `console` for private development. Use a configured sender for real delivery |
| `LLM_MODE`, `LLM_SYNTHETIC_TENANTS`, `GROQ_API_KEY` | Optional live planning settings described below |

For a fresh database, run the migrations, grant `vaultbi_api` to the dedicated login you provisioned, then seed the workspace and its accounts. In the grant example, use the name of your actual API login.

```bash
source .venv/bin/activate
python -m app.db.migrate
```

```sql
GRANT vaultbi_api TO vaultbi_runtime WITH INHERIT TRUE, SET TRUE;
```

```bash
python -m app.ingestion.verified_importer --rich-trends
python -m app.auth.bootstrap --username pilot_admin --email pilot_admin@example.com --seed-demo
```

Use the bootstrap prompts to set your own passwords. For an existing database, apply only its pending migrations using the direct owner connection. Confirm the target branch and database before applying them.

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

Check the database-backed API with `curl -fsS http://127.0.0.1:8000/healthz`, then open private forwarded port 3000. Use `/login` for the regular workspace and `/admin/login` for administrators. Sign out before switching portal or account in the same browser.

| Workspace | Where to start |
|---|---|
| Finance Analyst | Open Overview, inspect settled volume by currency, then use Copilot to inspect a receipt. |
| Compliance Officer | Open Review Queue. Review evidence for a pending analysis or inspect a recent decision. |
| Executive Viewer | Open the workspace and inspect eligible aggregate KPIs. |
| Administrator | Open Command Overview, then use Users & Access, Governance, or Model Studio. |

## Verify the admin access migration

Run the database suite on an isolated synthetic database before updating the pilot. The rollout runner uses a disposable PostgreSQL 18 container, applies migrations, and runs with simulated Groq and email delivery. With Docker and the project dependencies installed, run:

```bash
python -m pip install -e '.[dev]'
bash tests/run-codespaces-rollout.sh mock
```

The **Synthetic checks** GitHub Actions workflow runs the same backend suite and the frontend tests and build. It uses manual dispatch and requires no repository secrets. The workflow must be on the default branch before an operator can select a branch and dispatch it from the Actions tab.

To run selected tests against an existing synthetic test database, use a database named `vaultbi_test` or `vaultbi_test_<suffix>`. Set `VAULTBI_TEST_DATABASE_URL` and `VAULTBI_TEST_RUNTIME_URL` for its direct and restricted runtime connections, then run:

```bash
source .venv/bin/activate
python -m pytest tests/phase1/test_sql_migrations_static.py tests/phase1/test_db_roles_and_rls.py tests/phase2/test_auth_neon_e2e.py tests/phase2/test_runtime_and_reporting.py tests/phase3 -q
```

Migration `008` introduces admin invitations, `009` introduces published Model Studio guidance, and `010` introduces verified role changes. After the isolated checks pass, apply only the pending files, in order. The example applies `010` to a database that already has `001` through `009`. Supply the direct owner connection details without a password in `vaultbi_conn`.

```bash
psql -X -W "$vaultbi_conn" -v ON_ERROR_STOP=1 --single-transaction -f db/migrations/010_role_change_approval.sql
```

Restart the backend. Set `REFRESH_TOKEN_TTL_DAYS=30` for the pilot if its existing environment sets a shorter value. Older sessions can expire on their original schedule until renewed through user activity or a fresh sign-in.

## Invite an administrator

Open **Admin → Users & Access → Admin Invitations**. Select a verified account or enter a new recipient email. Add an audit reason and confirm your own current password. VaultBI issues the invitation. Recipients use its link to confirm the existing account password or to choose credentials for a new account, then sign in at `/admin/login`.

Set `APP_PUBLIC_ORIGIN` to the frontend's external HTTPS origin, without a trailing path. In console development mode, the operator sees a private test link in the authenticated form response. Real delivery uses the configured Gmail API or Brevo sender. Keep passwords, complete database URLs, and invitation links private.

`python -m app.auth.bootstrap` is for initial operator setup on a tenant without an administrator.

## Evaluate and publish Model Studio guidance

Sign in as an allowlisted administrator and open **Model Studio → Coaching & Evaluation**. Choose the payment or executive aggregate reference and define the metric, date range, currency, expected output, and intended roles. Save a draft, run its evaluation, and review the role checks and expected versus actual minor-unit totals before selecting **Publish guidance**. Edits to an unpublished draft require another evaluation. To revise published guidance, copy it to a new draft and retire the earlier version when it is superseded.

The evaluator uses two fixed settlement fixtures and a variation of each amount. It checks the draft SQL and role permissions locally. Published guidance can inform matching questions when the synthetic pilot provider is configured. Keep private feedback and source metadata in Studio. Under **Approved Sources**, register only references whose publisher, version, and permitted use you have reviewed. **Context Metadata** lists roles, activity counts, statuses, and timestamps.

## Connect the optional Groq model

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
