#!/usr/bin/env bash
# Optional LOCAL Docker laboratory. Never contacts Render or the pilot DB.
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
python_bin=${NEXUS_LAB_PYTHON:-python3}
"$python_bin" "$here/run_pg.py"
command -v docker >/dev/null || { echo 'BLOCKED: Docker unavailable; 0 PostgreSQL tests executed.' >&2; exit 2; }
[[ -S /var/run/docker.sock ]] || { echo 'BLOCKED: local Docker socket unavailable.' >&2; exit 2; }
"$python_bin" -c 'import psycopg' || { echo 'BLOCKED: install psycopg 3 in a disposable Python environment first.' >&2; exit 2; }
docker_cmd=(docker -H unix:///var/run/docker.sock)
"${docker_cmd[@]}" info >/dev/null
image=postgres:16
if ! "${docker_cmd[@]}" image inspect "$image" >/dev/null 2>&1; then
  "${docker_cmd[@]}" pull "$image"
fi
# Pin this execution to the image just inspected, avoiding a tag-change race.
image_id=$("${docker_cmd[@]}" image inspect "$image" --format '{{.Id}}')
"${docker_cmd[@]}" image inspect "$image_id" --format 'Image: {{.Id}} Digests: {{json .RepoDigests}}'
token=$("$python_bin" -c 'import secrets; print(secrets.token_hex(8))')
database="nexus_link_lab_$token"
container="nexus-link-lab-$token"
temporary_password=$("$python_bin" -c 'import secrets; print(secrets.token_hex(24))')
lab_dir=$(mktemp -d /tmp/nexus-link-lab.XXXXXXXX)
chmod 700 "$lab_dir"
mkdir "$lab_dir/socket"
chmod 777 "$lab_dir/socket"
cleanup() {
  local outcome=$?
  trap - EXIT
  "${docker_cmd[@]}" rm -fv "$container" >/dev/null 2>&1 || true
  rm -rf -- "$lab_dir"
  exit "$outcome"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
echo "Temporary laboratory container: $container"
"${docker_cmd[@]}" run --detach --name "$container" --network none \
  --memory 512m --cpus 1 --pids-limit 128 \
  --tmpfs /var/lib/postgresql/data:rw,nosuid,noexec,size=256m \
  --mount "type=bind,src=$lab_dir/socket,dst=/var/run/postgresql" \
  -e "POSTGRES_DB=$database" -e "POSTGRES_PASSWORD=$temporary_password" -e POSTGRES_HOST_AUTH_METHOD=reject \
  "$image_id" postgres -c listen_addresses= -c unix_socket_directories=/var/run/postgresql \
  -c max_connections=20 >/dev/null
ready=0
for ((attempt=0; attempt<30; attempt++)); do
  if "${docker_cmd[@]}" exec "$container" sh -c 'test "$(cat /proc/1/comm)" = postgres' && \
     "${docker_cmd[@]}" exec "$container" pg_isready -q -U postgres -d "$database"; then
    ready=1
    break
  fi
  sleep 1
done
[[ "$ready" == 1 ]] || { echo 'BLOCKED: temporary PostgreSQL did not become ready.' >&2; exit 2; }
"$python_bin" "$here/run_pg.py" --run-isolated --socket "$lab_dir/socket" --database "$database"
