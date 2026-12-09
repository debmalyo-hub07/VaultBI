# VaultBI synthetic-data pilot

VaultBI uses a Next.js frontend, a FastAPI backend, and a PostgreSQL database. This setup is for the private synthetic-data pilot.

## Run in GitHub Codespaces

Run the backend and frontend from the repository root in separate Bash terminals.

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

Keep these settings in the private repository-root `.env` or in deployment secrets. Use the restricted pooled login in `DATABASE_URL_RUNTIME` and reserve the direct owner connection for isolated migration and setup work.

## Verify the admin access migration

First apply migrations and run the database suite in a dedicated synthetic test cluster or branch. The suite intentionally requires an isolated database named `vaultbi_test` or `vaultbi_test_<suffix>`. Provide its direct and restricted runtime URLs as `VAULTBI_TEST_DATABASE_URL` and `VAULTBI_TEST_RUNTIME_URL`. When the local-only tests have been copied privately into Codespaces, run:

```bash
source .venv/bin/activate
python -m pytest tests/phase1/test_sql_migrations_static.py tests/phase1/test_db_roles_and_rls.py tests/phase2/test_auth_neon_e2e.py tests/phase2/test_runtime_and_reporting.py tests/phase3 -q
```

After the isolated checks pass, apply only the pending migration on an existing pilot database that already has migrations 001–007. Verify the owner connection's branch and database before this command. Supply the direct owner connection details without a password in `vaultbi_conn`.

```bash
psql -X -W "$vaultbi_conn" -v ON_ERROR_STOP=1 --single-transaction -f db/migrations/008_account_access.sql
```

Restart the backend. Set `REFRESH_TOKEN_TTL_DAYS=30` for the pilot if its existing environment sets a shorter value. Older sessions can expire on their original schedule until renewed through user activity or a fresh sign-in.

## Invite an administrator

Open **Admin → Users & Access → Admin Invitations**. Select a verified account or enter a new recipient email. Add an audit reason and confirm your own current password. VaultBI issues the invitation. Recipients use its link to confirm the existing account password or to choose credentials for a new account, then sign in at `/admin/login`.

Set `APP_PUBLIC_ORIGIN` to the frontend's external HTTPS origin, without a trailing path. In console development mode, the operator sees a private test link in the authenticated form response. Real delivery uses the configured Gmail API or Brevo sender. Keep passwords, complete database URLs, and invitation links private.

`python -m app.auth.bootstrap` is for initial operator setup on a tenant without an administrator.

## Evaluate and publish Model Studio guidance

Sign in as an allowlisted administrator and open **Model Studio → Coaching & Evaluation**. Choose the payment or executive aggregate reference and define the metric, date range, currency, expected output, and intended roles. Save a draft, run its evaluation, and review the role checks and expected versus actual minor-unit totals before selecting **Publish guidance**. Edits to an unpublished draft require another evaluation. To revise published guidance, copy it to a new draft and retire the earlier version when it is superseded.

The evaluator uses two fixed settlement fixtures and a variation of each amount. It checks the draft SQL and role permissions locally. Published guidance can inform matching questions when the synthetic pilot provider is configured. Keep private feedback and source metadata in Studio. Under **Approved Sources**, register only references whose publisher, version, and permitted use you have reviewed. **Context Metadata** lists roles, activity counts, statuses, and timestamps.

Run the isolated database checks before applying migration `009_model_studio_guidance.sql` to a synthetic pilot that already has migrations 001–008. Confirm the direct owner connection's Neon branch and database first.

```bash
psql -X -W "$vaultbi_conn" -v ON_ERROR_STOP=1 --single-transaction -f db/migrations/009_model_studio_guidance.sql
```

Restart the backend and check `/healthz`. To evaluate live planning separately, configure `GROQ_API_KEY`, `LLM_MODE=synthetic_pilot`, and `LLM_SYNTHETIC_TENANTS` privately and run the default model check under **Provider Health**. The check examines a structured plan and expected view for one fixed synthetic question. Use matching synthetic Copilot questions to evaluate end-to-end answer quality.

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
