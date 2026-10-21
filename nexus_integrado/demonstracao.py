"""Executar: python demonstracao.py  (apenas dados ficticios)."""
from nexus_engine import NexusMotor

motor=NexusMotor()
motor.register_provider('dentista_1',{'avaliacao':60,'retorno':30})
motor.register_patient('carlos','Carlos')
motor.register_patient('ana','Ana',accepts_early=True)
motor.register_patient('bruno','Bruno')
motor.add_slot('22out_14','dentista_1','2026-10-22T14:00:00-03:00','2026-10-22T15:00:00-03:00')
motor.add_slot('29out_14','dentista_1','2026-10-29T14:00:00-03:00','2026-10-29T15:00:00-03:00')
carlos=motor.add_appointment('carlos','22out_14','avaliacao')
motor.add_appointment('ana','29out_14','avaliacao')
motor.add_waitlist('bruno','avaliacao',[
    ('2026-10-29T12:00:00-03:00','2026-10-29T18:00:00-03:00')
], '2026-10-20T08:00:00-03:00')

print('1. Carlos cancelou:',motor.cancel(carlos))
primeira=motor.offer_next('22out_14','2026-10-20T09:00:00-03:00')
print('2. NEXUS oferece a Ana:',primeira)
resultado=motor.answer_offer(primeira['offer_id'],True,'2026-10-20T09:05:00-03:00')
print('3. Ana aceita e libera a vaga:',resultado)
segunda=motor.offer_next(resultado['freed_slot_id'],'2026-10-20T09:06:00-03:00')
print('4. NEXUS oferece a Bruno:',segunda)
confirmado=motor.answer_offer(segunda['offer_id'],True,'2026-10-20T09:07:00-03:00')
print('5. Bruno confirma:',confirmado)
print('6. Contabilizacao antes da realizacao:',motor.report())
motor.finish(resultado['appointment_id'],True)
motor.finish(confirmado['appointment_id'],True)
print('7. Apos Ana e Bruno comparecerem:',motor.report())
print('8. Historico auditavel:')
for a in motor.appointments():
    print('  ',a['name'],a['start_at'],a['status'],a['source'])
motor.close()
