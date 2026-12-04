------------------------- MODULE V8MultiPaciente -------------------------
(* Modelo do desenho em docs/specs/v8-multi-paciente.md.
   Atendimentos: um ativo por paciente; mensagem duplicada/reentregue;
   reserva de horario compartilhado; evento no Calendar com retry;
   consulta passada e reabertura. Seguranca apenas (sem vivacidade). *)
EXTENDS Naturals, FiniteSets

CONSTANTS Patients, Slots, MaxAtt        \* MaxAtt: limite de atendimentos por paciente

VARIABLES
  att,        \* [Patients -> 0..MaxAtt] contador de atendimentos abertos
  phase,      \* [Patients -> {"NONE","OPEN","BOOKING","BOOKED","PAST"}]
  slotOf,     \* [Patients -> Slots \cup {"-"}] horario reservado do atendimento atual
  slotOwner,  \* [Slots -> Patients \cup {"-"}] dono da reserva
  events,     \* [Slots -> 0..2] eventos criados no Calendar por horario
  replyTo,    \* conjunto de pares <<pacienteDono, pacienteDestino>> das respostas enviadas
  seen,       \* [Patients -> BOOLEAN] mensagem ja processada (idempotencia)
  taps,       \* [Patients -> 0..2] toques assinados do paciente (selecionar, confirmar); opcao A
  queued      \* [Patients -> BOOLEAN] primeira mensagem na caixa de numero novo (receptor so insere)

Vars == <<att, phase, slotOf, slotOwner, events, replyTo, seen, taps, queued>>

TypeOK ==
  /\ att \in [Patients -> 0..MaxAtt]
  /\ phase \in [Patients -> {"NONE","OPEN","BOOKING","BOOKED","PAST"}]
  /\ slotOf \in [Patients -> Slots \cup {"-"}]
  /\ slotOwner \in [Slots -> Patients \cup {"-"}]
  /\ events \in [Slots -> 0..2]
  /\ replyTo \subseteq (Patients \X Patients)
  /\ seen \in [Patients -> BOOLEAN]
  /\ taps \in [Patients -> 0..2]
  /\ queued \in [Patients -> BOOLEAN]

Init ==
  /\ att = [p \in Patients |-> 0]
  /\ phase = [p \in Patients |-> "NONE"]
  /\ slotOf = [p \in Patients |-> "-"]
  /\ slotOwner = [s \in Slots |-> "-"]
  /\ events = [s \in Slots |-> 0]
  /\ replyTo = {}
  /\ seen = [p \in Patients |-> FALSE]
  /\ taps = [p \in Patients |-> 0]
  /\ queued = [p \in Patients |-> FALSE]

\* Receptor (papel limitado): sem atendimento ativo, a mensagem so e ANEXADA a caixa de numero novo.
\* Nenhum atendimento, reserva ou resposta nasce aqui; reenvio com a mensagem ja na caixa e idempotente.
Enqueue(p) ==
  /\ phase[p] \in {"NONE","PAST"}
  /\ queued' = [queued EXCEPT ![p] = TRUE]
  /\ UNCHANGED <<att, phase, slotOf, slotOwner, events, replyTo, seen, taps>>

\* Worker (dono): abre o atendimento a partir da caixa; reabre depois de PAST.
WorkerOpen(p) ==
  /\ queued[p]
  /\ \/ /\ phase[p] = "NONE" /\ att[p] < MaxAtt
        /\ att' = [att EXCEPT ![p] = @ + 1]
        /\ phase' = [phase EXCEPT ![p] = "OPEN"]
        /\ UNCHANGED <<slotOf, slotOwner, events>>
     \/ /\ phase[p] = "PAST" /\ att[p] < MaxAtt
        /\ att' = [att EXCEPT ![p] = @ + 1]
        /\ phase' = [phase EXCEPT ![p] = "OPEN"]
        /\ slotOf' = [slotOf EXCEPT ![p] = "-"]
        /\ UNCHANGED <<slotOwner, events>>
  /\ queued' = [queued EXCEPT ![p] = FALSE]
  /\ replyTo' = replyTo \cup {<<p, p>>}
  /\ seen' = [seen EXCEPT ![p] = TRUE]
  /\ taps' = [taps EXCEPT ![p] = 0]

\* Reentrega da mesma mensagem: idempotente, nao muda atendimento.
Redeliver(p) ==
  /\ seen[p]
  /\ replyTo' = replyTo \cup {<<p, p>>}
  /\ UNCHANGED <<att, phase, slotOf, slotOwner, events, seen, taps, queued>>

\* Dois toques assinados do paciente (selecionar e confirmar); nao ha toque do profissional.
Tap(p) ==
  /\ phase[p] = "OPEN" /\ taps[p] < 2
  /\ taps' = [taps EXCEPT ![p] = @ + 1]
  /\ UNCHANGED <<att, phase, slotOf, slotOwner, events, replyTo, seen, queued>>

\* Paciente escolhe e confirma horario livre: reserva atomica.
Claim(p, s) ==
  /\ phase[p] = "OPEN" /\ taps[p] = 2 /\ slotOwner[s] = "-"
  /\ phase' = [phase EXCEPT ![p] = "BOOKING"]
  /\ slotOf' = [slotOf EXCEPT ![p] = s]
  /\ slotOwner' = [slotOwner EXCEPT ![s] = p]
  /\ UNCHANGED <<att, events, replyTo, seen, taps, queued>>

\* Calendar cria o evento; um retry pode repetir a chamada, mas o evento e unico (idempotente por reserva).
CalendarWrite(p) ==
  /\ phase[p] = "BOOKING"
  /\ LET s == slotOf[p] IN
     /\ events' = [events EXCEPT ![s] = IF @ = 0 THEN 1 ELSE @]
     /\ phase' = [phase EXCEPT ![p] = "BOOKED"]
  /\ replyTo' = replyTo \cup {<<p, p>>}
  /\ UNCHANGED <<att, slotOf, slotOwner, seen, taps, queued>>

\* O horario passa; a reserva libera o horario para os outros.
Pass(p) ==
  /\ phase[p] = "BOOKED"
  /\ LET s == slotOf[p] IN
     /\ slotOwner' = [slotOwner EXCEPT ![s] = "-"]
     /\ events' = [events EXCEPT ![s] = 0]
  /\ phase' = [phase EXCEPT ![p] = "PAST"]
  /\ UNCHANGED <<att, slotOf, replyTo, seen, taps, queued>>

\* Paciente cancela antes da consulta; libera horario e evento.
Cancel(p) ==
  /\ phase[p] = "BOOKED"
  /\ LET s == slotOf[p] IN
     /\ slotOwner' = [slotOwner EXCEPT ![s] = "-"]
     /\ events' = [events EXCEPT ![s] = 0]
  /\ phase' = [phase EXCEPT ![p] = "NONE"]
  /\ slotOf' = [slotOf EXCEPT ![p] = "-"]
  /\ replyTo' = replyTo \cup {<<p, p>>}
  /\ UNCHANGED <<att, seen, taps, queued>>

Next == \E p \in Patients :
  \/ Enqueue(p) \/ WorkerOpen(p) \/ Redeliver(p) \/ Tap(p) \/ CalendarWrite(p) \/ Pass(p) \/ Cancel(p)
  \/ \E s \in Slots : Claim(p, s)

Spec == Init /\ [][Next]_Vars

\* ---- Invariantes (seguranca) ----
\* S1: nunca dois pacientes com o mesmo horario reservado.
NoDoubleBooking ==
  \A p, q \in Patients : p # q =>
     ~(slotOf[p] # "-" /\ slotOf[p] = slotOf[q]
       /\ phase[p] \in {"BOOKING","BOOKED"} /\ phase[q] \in {"BOOKING","BOOKED"})
\* S2: no maximo um evento por horario.
OneEventPerSlot == \A s \in Slots : events[s] <= 1
\* S3: toda resposta vai ao proprio dono do atendimento (sem vazamento entre pacientes).
NoCrossPatientReply == \A r \in replyTo : r[1] = r[2]
\* S4: reserva consistente: dono do horario e o paciente com BOOKING/BOOKED.
OwnerConsistent ==
  \A s \in Slots : slotOwner[s] # "-" =>
     (slotOf[slotOwner[s]] = s /\ phase[slotOwner[s]] \in {"BOOKING","BOOKED"})
\* S5: evento existe so para reserva concluida ou em escrita; nunca sem dono.
EventHasOwner == \A s \in Slots : events[s] = 1 => slotOwner[s] # "-"
\* S6: consulta passada nao mantem horario ocupado.
PastReleases == \A p \in Patients : phase[p] = "PAST" =>
     (slotOf[p] = "-" \/ slotOwner[slotOf[p]] # p)
\* S7 (opcao A): toda reserva exige os dois toques assinados do proprio paciente.
BookingNeedsTwoTaps == \A p \in Patients : phase[p] \in {"BOOKING","BOOKED"} => taps[p] = 2
\* S8: a caixa de numero novo so guarda mensagem de quem NAO tem atendimento ativo (o receptor nao abre nada).
QueueOnlyWithoutRoute == \A p \in Patients : queued[p] => phase[p] \in {"NONE","PAST"}
=============================================================================
