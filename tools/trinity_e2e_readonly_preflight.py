#!/usr/bin/env python3
"""Read-only preflight for NEXUS sandbox endpoints; never creates appointments."""
import argparse
import json
import sys
import urllib.error
import urllib.request

DEFAULT_BASE = "https://nexus-whatsapp-webhook-probe.onrender.com"

def probe(base, path, timeout):
    url = base.rstrip("/") + path
    request = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return {"path": path, "status": response.status, "reachable": True}
    except urllib.error.HTTPError as error:
        return {"path": path, "status": error.code, "reachable": True}
    except (urllib.error.URLError, TimeoutError) as error:
        return {"path": path, "status": None, "reachable": False, "error_type": type(error).__name__}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default=DEFAULT_BASE, help="Authorized sandbox base URL")
    parser.add_argument("--timeout", type=float, default=12)
    args = parser.parse_args()
    if not args.base.startswith("https://"):
        parser.error("Only HTTPS endpoints are supported")
    checks = [probe(args.base, path, args.timeout) for path in ("/healthz", "/oauth/google/status")]
    print(json.dumps({"base": args.base, "checks": checks, "read_only": True}, indent=2))
    # OAuth 503 is a useful blocked result, not a successful E2E test.
    return 0 if checks[0]["status"] == 200 and checks[1]["status"] == 200 else 1

if __name__ == "__main__":
    sys.exit(main())
