"""Isolated, unauthenticated egress diagnostic; never proves actor identity."""
import json
import socket
import ssl
import urllib.error
import urllib.request

HOST = "api.github.com"
URL = "https://api.github.com/rate_limit"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # A response from a different URL must not count as target reachability.
        return None


def main():
    report = {"target": HOST, "dns": "not_tested", "https": "not_tested",
              "authenticated": False, "redirects": "blocked"}
    try:
        socket.getaddrinfo(HOST, 443, type=socket.SOCK_STREAM)
        report["dns"] = "ok"
    except Exception as exc:
        report["dns"] = type(exc).__name__
    try:
        # Preserve urllib's existing proxy policy, but expose no proxy URL.
        # Configured does not mean used: no_proxy may bypass it for this host.
        proxies = urllib.request.getproxies()
        report["https_proxy_configured"] = bool(proxies.get("https"))
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(proxies),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
            NoRedirect(),
        )
        request = urllib.request.Request(URL, headers={"User-Agent": "nexus-egress-probe/1.0"})
        with opener.open(request, timeout=12) as response:
            if response.geturl() != URL:
                report["https"] = "unexpected_response_url"
            else:
                report["https"] = response.status
    except urllib.error.HTTPError as exc:
        report["https"] = "redirect_blocked" if 300 <= exc.code < 400 else "http_error"
        report["http_status"] = exc.code
        report["error_origin"] = "unverified"
    except Exception as exc:
        # Do not print reason, headers, proxy address, URL query, or body.
        report["https"] = type(exc).__name__
    print(json.dumps(report, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
