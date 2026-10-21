"""Illustrates hypothetical NEXUS clinic plans. No messages or invoices."""
import json
from nexus_adaptacao.billing import SIMULATION_PLANS, quote, suggest_plan


def main():
    examples = [
        {"patients": n, "essential": quote(SIMULATION_PLANS["essencial"], n),
         "advanced": quote(SIMULATION_PLANS["avancado"], n),
         "suggestion": suggest_plan(n)}
        for n in (250, 350, 800, 1000)
    ]
    print(json.dumps({"simulation_only": True, "messages_sent": 0,
                      "no_actual_invoices": True, "examples": examples},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
