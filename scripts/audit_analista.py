"""Audita evidencias reais de reunioes; nao executa agentes nem simula encontros."""
import datetime as dt
import json
import os
import urllib.request

AGENTS = ("Morpheus", "Skynet", "Trinity", "Oraculo", "Smith", "Merovingio")
ISSUE = 72

def fetch_comments(repo, token):
    url = f"https://api.github.com/repos/{repo}/issues/{ISSUE}/comments?per_page=100"
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "nexus-analista-audit",
    })
    with urllib.request.urlopen(req, timeout=20) as response:
        return json.load(response)

def audit(comments, now):
    cutoff = now - dt.timedelta(hours=24)
    found = {}
    for comment in comments:
        body = comment.get("body", "")
        if "[NEXUS-REUNIAO-VERIFICADA]" not in body:
            continue
        timestamp = dt.datetime.fromisoformat(comment["created_at"].replace("Z", "+00:00"))
        if timestamp < cutoff:
            continue
        for agent in AGENTS:
            if f"Agente: {agent}" in body and "Evidencia:" in body and "Resultado:" in body:
                found[agent] = {"comment_url": comment.get("html_url"), "date": comment["created_at"]}
    return {
        "generated_at": now.isoformat(),
        "issue": ISSUE,
        "verified_by_comment_format_only": sorted(found),
        "without_recent_evidence": [a for a in AGENTS if a not in found],
        "evidence": found,
        "warning": "Formato e recencia nao provam reuniao real; revisar evidencias manualmente.",
    }

def main():
    repo = os.environ["GH_REPOSITORY"]
    token = os.environ["GH_TOKEN"]
    now = dt.datetime.now(dt.timezone.utc)
    report = audit(fetch_comments(repo, token), now)
    with open("analista-auditoria.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("## Auditoria diaria do Analista\n\n")
            f.write("Agentes sem evidencia recente: " + ", ".join(report["without_recent_evidence"]) + "\n\n")
            f.write("A auditoria nao realiza reunioes nem comprova participacao humana/autonoma.\n")
    print(json.dumps(report, ensure_ascii=False))

if __name__ == "__main__":
    main()
