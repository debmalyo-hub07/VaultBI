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
interpreters=()
if [[ -n ${VIRTUAL_ENV:-} ]]; then
  interpreters+=("$VIRTUAL_ENV/bin/python" "$VIRTUAL_ENV/Scripts/python.exe")
fi
interpreters+=(.venv/bin/python .venv/Scripts/python.exe python3.12 python3.13 python3 python)
python_bin=""
for candidate in "${interpreters[@]}"; do
  if "$candidate" -c 'import sys; sys.exit(sys.version_info[:2] not in ((3, 12), (3, 13)))' 2>/dev/null; then
    python_bin=$candidate
    break
  fi
done
if [[ -z $python_bin ]]; then
  echo "VaultBI requires Python 3.12 or 3.13. Create a Python 3.12 virtual environment as described in README.md." >&2
  exit 1
fi
"$python_bin" --version
"$python_bin" -c 'import pglast; print("PostgreSQL parser:", pglast.get_postgresql_version())'

owner_password=$("$python_bin" -c 'import secrets; print(secrets.token_hex(24))')
runtime_password=$("$python_bin" -c 'import secrets; print(secrets.token_hex(24))')
if [[ ${GITHUB_ACTIONS:-} == true ]]; then
  printf '::add-mask::%s\n' "$owner_password" "$runtime_password"
fi
container=$(docker run --rm -d -p 127.0.0.1::5432 \
  -e POSTGRES_DB=vaultbi_test_rollout -e POSTGRES_PASSWORD="$owner_password" postgres:18)
tools_dir=""
cleanup() {
  docker rm -f "$container" >/dev/null || true
  if [[ -n $tools_dir ]]; then
    rm -f -- "$tools_dir/pg_dump" "$tools_dir/pg_restore"
    rmdir -- "$tools_dir"
  fi
}
trap cleanup EXIT

port=$(docker port "$container" 5432/tcp)
port=${port##*:}
for ((attempt = 0; attempt < 30; attempt++)); do
  if docker exec "$container" pg_isready -q -h 127.0.0.1 -U postgres -d vaultbi_test_rollout; then
    break
  fi
  sleep 1
done
docker exec "$container" pg_isready -h 127.0.0.1 -U postgres -d vaultbi_test_rollout

if [[ ${1:-mock} == mock ]]; then
  # Run both utilities in the same PostgreSQL 18 container as the disposable DB.
  # No host client install, TTY, shell interpolation of credentials or dump files.
  for test_file in tests/phase1/test_{migration_tracking,recovery}.py; do
    [[ -s $test_file ]] || { echo "Missing required test file: $test_file" >&2; exit 1; }
  done
  tools_dir=$(mktemp -d)
  for tool in pg_dump pg_restore; do
    {
      printf '#!/usr/bin/env bash\nset -euo pipefail\n'
      printf 'container=%q\ntool=%q\nport=%q\n' "$container" "$tool" "$port"
      cat <<'CLIENT'
if [[ $# == 1 && $1 == --version ]]; then
  exec docker exec "$container" "$tool" --version
fi
[[ $1 == --no-password && $2 == --host=127.0.0.1 && $3 == --port && $4 == "$port" ]] || exit 2
shift 4
exec docker exec -i -e PGPASSWORD "$container" "$tool" --no-password --host=127.0.0.1 --port 5432 "$@"
CLIENT
    } > "$tools_dir/$tool"
    chmod 700 "$tools_dir/$tool"
    "$tools_dir/$tool" --version
  done
  export PATH="$tools_dir:$PATH" VAULTBI_REQUIRE_RECOVERY=1
fi

export VAULTBI_TEST_DATABASE_URL="postgresql://postgres:${owner_password}@127.0.0.1:${port}/vaultbi_test_rollout"
export VAULTBI_TEST_RUNTIME_URL="postgresql://vaultbi_runtime_test:${runtime_password}@127.0.0.1:${port}/vaultbi_test_rollout"
unset VAULTBI_TEST_POOLER_URL
DATABASE_URL_DIRECT="$VAULTBI_TEST_DATABASE_URL" "$python_bin" -m app.db.migrate
docker exec -i "$container" psql -X -U postgres -d vaultbi_test_rollout -v ON_ERROR_STOP=1 <<SQL
CREATE ROLE vaultbi_runtime_test LOGIN PASSWORD '$runtime_password';
GRANT vaultbi_api TO vaultbi_runtime_test WITH INHERIT TRUE, SET TRUE;
SQL

if [[ ${1:-mock} == live ]]; then
  "$python_bin" -m pytest tests/phase3/test_pilot_eval.py -s -q
elif [[ ${GITHUB_ACTIONS:-} == true ]]; then
  "$python_bin" -m pytest tests -q -ra --show-capture=no
else
  "$python_bin" -m pytest tests -s -q -ra
fi
