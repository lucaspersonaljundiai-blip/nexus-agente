"""Export only audit metadata encrypted to an isolated audit recipient.

No source snippets, matching text, secret values, scanner messages or plaintext
report artifacts. This does not classify, suppress, or approve any finding.
The embedded certificate is PUBLIC; its private key stays outside the repository.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

CERT = """-----BEGIN CERTIFICATE-----
MIIEHzCCAoegAwIBAgIUbYkHFMV4JyAfmplSHrmjW3bfY4QwDQYJKoZIhvcNAQEL
BQAwHzEdMBsGA1UEAwwUTkVYVVMgaXNvbGF0ZWQgYXVkaXQwHhcNMjYxMjA0MjIz
NDI3WhcNMjYxMjExMjIzNDI3WjAfMR0wGwYDVQQDDBRORVhVUyBpc29sYXRlZCBh
dWRpdDCCAaIwDQYJKoZIhvcNAQEBBQADggGPADCCAYoCggGBALflvNkFLKGWC4sz
7U9X/p4vxXMlFVVs0ekHnd8AgT2Sq2yOijgYbae/pwidtCwbDRdr3PRdjnRjF3VS
9XLfzalZr94aZ1IH7bMvn3UyGjxVsGuSlWm+pi+bVmDqn/SdM4141jdW6++CraP5
yRd7FYXeZmclPdeutlBtorwiubRjy9i/cdh1Zz3bJGZmiWY2AlnTDYyADahGM80f
CHAeMRwJEsdgnhf7Qwg5EqMBgiAdmCHEbM6EgD4X5OFitFvYTNWZGyyAJ8rKwKUs
sxd6/paYE//RjHpbspAzgs5Vckrh18yCwV7WvnYA4B/fO2iLz1oxD8R0vIlk/5ny
4ldM8qW6Eml5jCG3uUndOnNDLB+88fzY/8wnAbeqhy9XqJgGvivK/soeoVE4/vi/
FU+rs/y5bPaLI0QUkKJt/J/PLuAkXU4KdWUhQ8INgK05Gs1255ubPlOM4p+FSlSr
lBtqrAlPzSX8riALo6mp+DfpmqfABTm5S25LMFq/kidawNb9SQIDAQABo1MwUTAd
BgNVHQ4EFgQUzvyKJZz/cx7ufgN/20PZPBFb0pcwHwYDVR0jBBgwFoAUzvyKJZz/
cx7ufgN/20PZPBFb0pcwDwYDVR0TAQH/BAUwAwEB/zANBgkqhkiG9w0BAQsFAAOC
AYEAPz5wqoN1X5WydX6iwW571J0ErWe9/8kLS2a5SWFsrLvL7bybt5y/hy5pq+8m
IpLEYr9enk5FYmMbGYfVMidt858n8WTaxh+11wVDgo7mTJKytDSQIc1ajItdzY+N
Lbir4lydjqCHyId7X070m7yLD/eLWFWBqJTuTtoyocZkg7fz0wT+BHGi+RLgjep+
aAU3GxxuBoAClpJ9eb9X3c+0mEG27v8JBp3WQzkZzGgJpUXO3cHqLzWrnRYBL5IF
Q/I6vsOlNOtipxjqAK5UvcZfocBtwgibESOG89XYrP5XEMgWxmDsI3MsC71EEpHO
n+VpnNbs5TCx3t0ZgbQ3t75yaiwrVbLfxm3Hg8nWUOPSe+tu0GWz8zk1ntLbvfB7
cqJp1z5bZFY8UNepO8gXMP9PnMHOEMzi5HQRgCUM4t7J/glUH3zCeCp++MSZMEIi
e7IOsrFimCdwD2pt0GbZG2J376B1cId/bx0weEGGkaSE3T3ufq/KlP//+6k7UhEv
u0U7
-----END CERTIFICATE-----
"""


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def semgrep_metadata(data):
    findings = data["results"]
    if not isinstance(findings, list):
        raise ValueError("invalid results")
    return [{
        "rule": f["check_id"], "file": f["path"],
        "start_line": f["start"]["line"], "end_line": f["end"]["line"],
        "severity": f["extra"]["severity"],
    } for f in findings]


def gitleaks_metadata(data, snapshot=None):
    if data is None:
        return []
    if not isinstance(data, list):
        raise ValueError("invalid results")
    items = []
    for finding in data:
        item = {k: finding.get(k) for k in
                ("RuleID", "File", "StartLine", "EndLine", "Commit", "Fingerprint")}
        # Do not retain any other field, including Secret, Match or Entropy.
        if snapshot and isinstance(item["File"], str):
            item["File"] = item["File"].removeprefix(snapshot + "/")
        items.append(item)
    return items


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ("semgrep", "gitleaks"):
        raise ValueError("invalid mode")
    mode = sys.argv[1]
    directory = Path(os.environ["RUNNER_TEMP"])
    if mode == "semgrep":
        reports = {"findings": semgrep_metadata(read(directory / "semgrep-private.json"))}
    else:
        reports = {
            "history": gitleaks_metadata(read(directory / "gitleaks-history.json")),
            "current": gitleaks_metadata(read(directory / "gitleaks-current.json")),
        }
    payload = json.dumps({"schema": 1, "scanner": mode,
                          "commit": os.environ.get("GITHUB_SHA"),
                          "reports": reports}, ensure_ascii=True).encode()
    with tempfile.TemporaryDirectory(dir=directory) as temporary:
        certificate = Path(temporary) / "recipient.pem"
        certificate.write_text(CERT, encoding="ascii")
        # Fail closed if the short-lived recipient certificate has expired.
        subprocess.run(["/usr/bin/openssl", "x509", "-checkend", "0", "-noout",
                        "-in", str(certificate)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        sealed = subprocess.run(
            ["/usr/bin/openssl", "cms", "-encrypt", "-binary", "-aes-256-gcm",
             "-outform", "DER", str(certificate)], input=payload, check=True,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
    if not sealed:
        raise ValueError("empty encrypted result")
    destination = directory / ("nexus-" + mode + "-audit.der")
    with destination.open("xb") as handle:
        handle.write(sealed)
    print("Encrypted metadata ready")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit("AUDIT_METADATA_EXPORT_FAILED")
