#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
export NEXUS_ALLOW_DISPOSABLE_PG=fictitious-local-service-only
python tools/twohour_pg_validation/test_whatsapp_reply_acl_pg.py
