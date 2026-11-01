#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
psql --version
export NEXUS_ALLOW_DISPOSABLE_PG=fictitious-local-service-only
python tools/twohour_pg_validation/test_activation_acl_pg.py
