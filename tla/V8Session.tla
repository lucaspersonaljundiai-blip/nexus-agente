---- MODULE V8Session ----
\* Modelo da maquina de fases da sessao V8 (espelha _NEXT em scripts/v8_session_store.py).
EXTENDS Naturals
VARIABLE phase
Phases == {"NEEDS_OFFER","OFFERED","SELECTED","AWAITING_PROFESSIONAL","APPROVED",
           "NEEDS_REOFFER","BOOKING","BOOKED","HOLD","EXPIRED"}
Terminal == {"BOOKED","HOLD","EXPIRED"}
Init == phase = "NEEDS_OFFER"
Step(a,b) == phase = a /\ phase' = b
Next == \/ Step("NEEDS_OFFER","OFFERED") \/ Step("OFFERED","SELECTED")
        \/ Step("SELECTED","AWAITING_PROFESSIONAL") \/ Step("AWAITING_PROFESSIONAL","APPROVED")
        \/ Step("APPROVED","BOOKING") \/ Step("BOOKING","BOOKED")
        \/ (phase \in {"NEEDS_OFFER","OFFERED","SELECTED","AWAITING_PROFESSIONAL","APPROVED","NEEDS_REOFFER"}
            /\ phase' \in {"NEEDS_REOFFER","HOLD","EXPIRED"})
        \/ Step("BOOKING","HOLD")
        \/ (phase \in {"SELECTED","AWAITING_PROFESSIONAL","NEEDS_REOFFER"} /\ phase' = "NEEDS_OFFER")
Spec == Init /\ [][Next]_phase
TypeOK == phase \in Phases
\* Seguranca: so se chega a BOOKED passando por APPROVED -> BOOKING.
BookedOnlyViaBooking == [][(phase' = "BOOKED") => (phase = "BOOKING")]_phase
TerminalStays == [][(phase \in Terminal) => (phase' = phase)]_phase
====
