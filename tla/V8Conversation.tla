---- MODULE V8Conversation ----
\* Bounded product contract, not an implementation proof.
\* Old reservation and new conversation are different identities.
EXTENDS Naturals
VARIABLES oldBooking, fresh, pending, reply, audio, consent, writes
vars == <<oldBooking, fresh, pending, reply, audio, consent, writes>>
Intents == {"GREETING","UNKNOWN","NEW","STATUS","CANCEL","RESCHEDULE"}
Replies == {"CLARIFY","NEW_INTAKE","RECEIPT","CANCEL_REVIEW","CHANGE_REVIEW"}
Response(i) == CASE i \in {"GREETING","UNKNOWN"} -> "CLARIFY"
                  [] i = "NEW" -> "NEW_INTAKE"
                  [] i = "STATUS" -> "RECEIPT"
                  [] i = "CANCEL" -> "CANCEL_REVIEW"
                  [] OTHER -> "CHANGE_REVIEW"
Init == /\ oldBooking = "BOOKED"
        /\ fresh = "NONE"
        /\ pending = "NONE"
        /\ reply = "NONE"
        /\ audio = FALSE
        /\ consent = FALSE
        /\ writes = 0
Receive(i) == /\ pending = "NONE"
              /\ i \in Intents
              /\ pending' = i
              /\ reply' = "NONE"
              /\ audio' = FALSE
              /\ UNCHANGED <<oldBooking,fresh,consent,writes>>
Audio == /\ pending \in Intents /\ ~audio
         /\ audio' = TRUE
         /\ UNCHANGED <<oldBooking,fresh,pending,reply,consent,writes>>
Respond == /\ pending \in Intents /\ audio /\ reply = "NONE"
           /\ reply' = Response(pending)
           /\ fresh' = IF pending = "NEW" /\ fresh = "NONE" THEN "INTAKE" ELSE fresh
           /\ UNCHANGED <<oldBooking,pending,audio,consent,writes>>
Finish == /\ reply \in Replies
          /\ pending' = "NONE" /\ reply' = "NONE" /\ audio' = FALSE
          /\ UNCHANGED <<oldBooking,fresh,consent,writes>>
Confirm == /\ fresh = "INTAKE" /\ pending = "NONE"
           /\ consent' = TRUE /\ fresh' = "APPROVED"
           /\ UNCHANGED <<oldBooking,pending,reply,audio,writes>>
Book == /\ fresh = "APPROVED" /\ consent /\ writes = 0 /\ pending = "NONE"
        /\ writes' = 1 /\ fresh' = "BOOKED"
        /\ UNCHANGED <<oldBooking,pending,reply,audio,consent>>
Next == (\E i \in Intents: Receive(i)) \/ Audio \/ Respond \/ Finish \/ Confirm \/ Book
Spec == Init /\ [][Next]_vars /\ WF_vars(Audio) /\ WF_vars(Respond) /\ WF_vars(Finish)
TypeOK == /\ oldBooking = "BOOKED" /\ fresh \in {"NONE","INTAKE","APPROVED","BOOKED"}
          /\ pending \in Intents \cup {"NONE"} /\ reply \in Replies \cup {"NONE"}
          /\ audio \in BOOLEAN /\ consent \in BOOLEAN /\ writes \in 0..1
NoOldReceipt == reply = "RECEIPT" => pending = "STATUS"
AudioFirst == reply # "NONE" => audio
FreshIntake == reply = "NEW_INTAKE" => fresh # "NONE"
NoUnauthorizedWrite == writes > 0 => consent /\ fresh = "BOOKED"
AnswersEventually == (pending # "NONE" /\ reply = "NONE") ~> (reply # "NONE")
====
