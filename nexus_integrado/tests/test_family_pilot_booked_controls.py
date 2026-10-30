"""Offline response regression: no cancellation, reschedule or human dispatch."""
import unittest
from unittest.mock import Mock, patch
from nexus_adaptacao import family_pilot_pg as p


class BookedControlTests(unittest.TestCase):
    def turn(self, text, *, calendar=True, stage='booked', input_kind='text', window='open'):
        session = {'stage': stage}
        cursor = Mock()
        cursor.execute.side_effect = AssertionError('No storage mutation or lookup')
        with patch.object(p, '_get_session', return_value=session), \
             patch.object(p, '_save_session') as save, \
             patch('nexus_adaptacao.family_pilot_window.phase', return_value=window):
            reply = p._patient_turn(cursor, 'clinic', 'a'*64, text,
                enforce_window=True, capture_confirmation=True,
                _confirmation_event_digest='b'*64, input_kind=input_kind,
                _calendar=object() if calendar else None, _calendar_pending={},
                offer_ttl_seconds=60, digest_key=b'x'*32, reply_plan={})
            save.assert_not_called()
            cursor.execute.assert_not_called()
            self.assertEqual(session, {'stage': stage})
            return reply

    def test_booked_commands_honestly_report_no_change_or_dispatch(self):
        for calendar in (False, True):
            for command in ('CANCELAR', 'REMARCAR', 'HUMANO'):
                with self.subTest(calendar=calendar, command=command):
                    reply = self.turn(command, calendar=calendar)
                    self.assertIn('Nenhum agendamento foi alterado', reply)
                    self.assertIn('solicite atendimento ao responsavel pelo teste', reply)
                    self.assertIn('nao foi notificado automaticamente', reply)
                    self.assertIn('Cancelamento e remarcacao nao estao disponiveis neste canal', reply)

    def test_unrelated_booked_text_unchanged(self):
        self.assertEqual(self.turn('REINICIAR'), 'Solicitacao ja registrada. Aguarde o resultado; nenhuma nova confirmacao foi emitida.')
        self.assertEqual(self.turn('OI', calendar=False), 'Ja existe um agendamento ficticio confirmado para voce.')

    def test_interactive_title_cannot_become_command(self):
        self.assertEqual(self.turn('CANCELAR', input_kind='button_reply'),
            'Solicitacao ja registrada. Aguarde o resultado; nenhuma nova confirmacao foi emitida.')

    def test_closed_window_still_wins(self):
        from nexus_adaptacao.family_pilot_window import phase_reply
        self.assertEqual(self.turn('CANCELAR', window='closed'), phase_reply('closed'))

    def test_parar_normalization_unchanged(self):
        from tests.test_family_pilot_pg import event, PHONE
        for command in ('PARAR','STOP','NEXUS_CONVITE_NAO'):
            self.assertEqual(p._parse(event(text=command), phone_id=PHONE)['body'], 'PARAR')

if __name__ == '__main__':
    unittest.main()
