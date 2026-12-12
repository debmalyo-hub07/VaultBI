#!/usr/bin/env bash
set -euo pipefail

case "${1:-mock}" in
  mock)
    unset VAULTBI_PILOT_LIVE_EVAL GROQ_API_KEY
    export LLM_MODE=off
    ;;
  live)
    : "${GROQ_API_KEY:?Set GROQ_API_KEY privately before running the live evaluation.}"
    export VAULTBI_PILOT_LIVE_EVAL=1
    ;;
  *) printf 'Usage: bash tests/run-codespaces-rollout.sh [mock|live]\n' >&2; exit 2 ;;
esac

cd "$(dirname "${BASH_SOURCE[0]}")/.."
export PYTHON_DOTENV_DISABLED=1 APP_ENV=test EMAIL_OTP_PROVIDER=console
unset DATABASE_URL_DIRECT DATABASE_URL_POOLER DATABASE_URL_RUNTIME
python -c 'import pglast; print("PostgreSQL parser:", pglast.get_postgresql_version())'

owner_password=$(python -c 'import secrets; print(secrets.token_hex(24))')
runtime_password=$(python -c 'import secrets; print(secrets.token_hex(24))')
if [[ ${GITHUB_ACTIONS:-} == true ]]; then
  printf '::add-mask::%s\n' "$owner_password" "$runtime_password"
fi
container=$(docker run --rm -d -p 127.0.0.1::5432 \
  -e POSTGRES_DB=vaultbi_test_rollout -e POSTGRES_PASSWORD="$owner_password" postgres:18)
trap 'docker rm -f "$container" >/dev/null' EXIT

port=$(docker port "$container" 5432/tcp)
port=${port##*:}
for ((attempt = 0; attempt < 30; attempt++)); do
  if docker exec "$container" pg_isready -q -h 127.0.0.1 -U postgres -d vaultbi_test_rollout; then
    break
  fi
  sleep 1
done
docker exec "$container" pg_isready -h 127.0.0.1 -U postgres -d vaultbi_test_rollout

export VAULTBI_TEST_DATABASE_URL="postgresql://postgres:${owner_password}@127.0.0.1:${port}/vaultbi_test_rollout"
export VAULTBI_TEST_RUNTIME_URL="postgresql://vaultbi_runtime_test:${runtime_password}@127.0.0.1:${port}/vaultbi_test_rollout"
unset VAULTBI_TEST_POOLER_URL
DATABASE_URL_DIRECT="$VAULTBI_TEST_DATABASE_URL" python -m app.db.migrate
docker exec -i "$container" psql -X -U postgres -d vaultbi_test_rollout -v ON_ERROR_STOP=1 <<SQL
CREATE ROLE vaultbi_runtime_test LOGIN PASSWORD '$runtime_password';
GRANT vaultbi_api TO vaultbi_runtime_test WITH INHERIT TRUE, SET TRUE;
SQL

if [[ ${1:-mock} == live ]]; then
  python -m pytest tests/phase3/test_pilot_eval.py -s -q
elif [[ ${GITHUB_ACTIONS:-} == true ]]; then
  python -m pytest tests -q -ra --show-capture=no
else
  python -m pytest tests -s -q -ra
fi
