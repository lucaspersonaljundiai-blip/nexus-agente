"""Isolated, unauthenticated GitHub egress probe. No patient data or tokens."""
import json
import socket
import ssl
import urllib.error
import urllib.request

HOST = "api.github.com"

def main():
    report = {"target": HOST, "dns": "not_tested", "https": "not_tested"}
    try:
        socket.getaddrinfo(HOST, 443, type=socket.SOCK_STREAM)
        report["dns"] = "ok"
    except Exception as exc:
        report["dns"] = type(exc).__name__
    try:
        request = urllib.request.Request(
            "https://api.github.com/rate_limit",
            headers={"User-Agent": "nexus-egress-probe/1.0"},
        )
        with urllib.request.urlopen(request, timeout=12, context=ssl.create_default_context()) as response:
            report["https"] = response.status
    except urllib.error.HTTPError as exc:
        report["https"] = exc.code
    except Exception as exc:
        report["https"] = type(exc).__name__
    print(json.dumps(report, sort_keys=True), flush=True)

if __name__ == "__main__":
    main()
