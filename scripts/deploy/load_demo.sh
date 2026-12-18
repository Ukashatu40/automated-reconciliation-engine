#!/usr/bin/env bash
# Puts six weeks of demonstration data, ending now, into a hosted database such as Neon.
#
#   TARGET_DATABASE_URL='postgresql://...' scripts/deploy/load_demo.sh
#
# The history is played through the engine on this machine, against a temporary PostgreSQL, and
# copied over in one go: playing it across the internet would take one round trip per statement.
# Run it again whenever the demonstration has grown old. Data already in the target is REPLACED,
# after a question. Its API keys are kept, except keys that belong to a named user.
set -euo pipefail
cd "$(dirname "$0")/../.."

: "${TARGET_DATABASE_URL:?set it to the connection string of the hosted database}"
IMAGE="${RECON_IMAGE:-recon-api}"
DAYS="${DAYS:-}"

# One copy of the address, without a driver name. Neon's pooled address (-pooler) cannot run
# migrations; the direct one differs only in that word.
target="${TARGET_DATABASE_URL/+psycopg/}"
export TARGET="${target/-pooler./.}"

run="recon-load-$$"
export POSTGRES_PASSWORD="local-$$-$RANDOM"
export LOCAL="postgresql://recon_app:${POSTGRES_PASSWORD}@${run}:5432/recon"

cleanup() {
  docker rm -f "$run" >/dev/null 2>&1 || true
  docker network rm "$run" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker image inspect "$IMAGE" >/dev/null 2>&1 || {
  echo "The image $IMAGE is missing. Run: make deploy-data" >&2
  exit 1
}

# The PostgreSQL version is the oldest the target may have: its dump loads into newer ones.
docker network create "$run" >/dev/null
docker run -d --name "$run" --network "$run" --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_USER=recon_app -e POSTGRES_PASSWORD -e POSTGRES_DB=recon -e TARGET -e LOCAL \
  postgres:15-alpine >/dev/null

# Passwords travel in the environment, never on a command line.
engine() { # engine <url> <command...>
  local DATABASE_URL="$1"
  shift
  export DATABASE_URL
  docker run --rm --network "$run" -e DATABASE_URL -e RECON_KEEP_FILES_IN_DATABASE=1 "$IMAGE" "$@"
}
inside() { docker exec -i "$run" sh -euc "$1"; }
on_target() { inside "psql \"\$TARGET\" -v ON_ERROR_STOP=1 -qAtX"; }

echo "1/4  Bringing the target's schema up to date"
engine "$TARGET" alembic upgrade head

files="$(echo 'SELECT count(*) FROM ingestion_files' | on_target)"
if [ "$files" != 0 ] && [ "${REPLACE:-}" != yes ]; then
  host="${TARGET#*@}"
  printf 'The database at %s holds %s files. Replace everything in it? Type yes: ' \
    "${host%%/*}" "$files"
  read -r answer
  [ "$answer" = yes ] || { echo "Nothing was changed."; exit 1; }
fi

echo "2/4  Playing the history (several minutes)"
for _ in $(seq 60); do
  # Over TCP: the image's first start, which sets up the role, listens on the socket only.
  inside 'pg_isready -q -h 127.0.0.1 -U recon_app -d recon' && break
  sleep 1
done
engine "$LOCAL" alembic upgrade head
columns='id, key_hash, name, role, created_at, revoked_at'
inside "psql \"\$TARGET\" -v ON_ERROR_STOP=1 -qX \
    -c \"COPY (SELECT $columns FROM api_keys WHERE user_id IS NULL) TO STDOUT\" \
  | psql \"\$LOCAL\" -v ON_ERROR_STOP=1 -qX -c \"COPY api_keys ($columns) FROM STDIN\""
keys="$(engine "$LOCAL" python -m recon.cli.seed --story ${DAYS:+--days "$DAYS"} | tee /dev/stderr)"

echo "3/4  Copying it to the target, in one transaction"
inside '
  pg_dump "$LOCAL" --data-only --no-owner --exclude-table=alembic_version -f /tmp/data.sql
  {
    psql "$LOCAL" -qAtX -c "
      SELECT '"'"'TRUNCATE '"'"' || string_agg(format('"'"'%I.%I'"'"', schemaname, tablename), '"'"', '"'"') || '"'"' CASCADE;'"'"'
      FROM pg_tables
      WHERE schemaname IN ('"'"'public'"'"', '"'"'audit'"'"') AND tablename <> '"'"'alembic_version'"'"'"
    cat /tmp/data.sql
  } | psql "$TARGET" -v ON_ERROR_STOP=1 -qX --single-transaction >/dev/null'

echo "4/4  Comparing the two databases"
count='SELECT (SELECT count(*) FROM ingestion_files), (SELECT count(*) FROM normalised_transactions),
  (SELECT count(*) FROM match_results), (SELECT count(*) FROM exceptions),
  (SELECT count(*) FROM audit.audit_log)'
here="$(echo "$count" | inside 'psql "$LOCAL" -qAtX')"
there="$(echo "$count" | on_target)"
[ "$here" = "$there" ] || { echo "The counts differ: $here here, $there there" >&2; exit 1; }
# Quietly: a hosted owner may not analyse the server's own catalogues, and is told so each time.
echo 'SET client_min_messages = error; ANALYZE' | on_target
size="$(echo 'SELECT pg_size_pretty(pg_database_size(current_database()))' | on_target)"
echo "Loaded (files|transactions|matches|exceptions|audit entries: $there). Database size: $size."
case "$keys" in
  *"shown once"*) echo "The API keys are printed above, once. Keep them." ;;
  *) echo "The API keys you already have still work." ;;
esac
