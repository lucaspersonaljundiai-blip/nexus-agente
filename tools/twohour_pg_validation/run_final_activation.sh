#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${NEXUS_ALLOW_DISPOSABLE_PG:?Explicit disposable service acknowledgement required}"
python tools/twohour_pg_validation/test_final_activation_pg.py
