#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${NEXUS_ALLOW_DISPOSABLE_PG:?Explicit disposable acknowledgement required}"
python tools/twohour_pg_validation/test_receipt_change_v2_pg.py
