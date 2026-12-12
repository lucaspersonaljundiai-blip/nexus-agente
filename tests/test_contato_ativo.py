import asyncio
from datetime import date, datetime, timedelta
from unittest import mock

import pytest

from bot import config, contato_ativo as ca, db


@pytest.fixture(autouse=True)
def banco(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))
    db.iniciar()


SEG = date(2026, 12, 14)   # segunda-feira


def test_semana_fecha_sexta_21h():
    assert not ca.semana_fechada(datetime(2026, 12, 18, 20, 59))
    assert ca.semana_fechada(datetime(2026, 12, 18, 21, 0))
    assert not ca.semana_fechada(datetime(2026, 12, 14, 9, 0))


def test_falta_semana_inteira_conta_so_seg_a_sex():
    previstas = [date(2026, 12, 14), date(2026, 12, 16)]
    assert ca.faltou_semana(previstas, [], SEG)
    assert not ca.faltou_semana(previstas, [date(2026, 12, 16)], SEG)
    # presença no sábado não conta como presença da semana
    assert ca.faltou_semana(previstas, [date(2026, 12, 19)], SEG)
    # sem aula prevista na semana, não há falta
    assert not ca.faltou_semana([], [], SEG)


def test_pagamento_lembrete_aviso_e_cobrancas():
    venc = date(2026, 12, 20)
    assert ca.acoes_pagamento(venc, date(2026, 12, 17), False, (3, 6)) == ["lembrete"]
    assert ca.acoes_pagamento(venc, venc, False, (3, 6)) == ["aviso"]
    assert ca.acoes_pagamento(venc, date(2026, 12, 23), False, (3, 6)) == ["cobranca_1"]
    assert ca.acoes_pagamento(venc, date(2026, 12, 26), False, (3, 6)) == ["cobranca_2"]
    assert ca.acoes_pagamento(venc, date(2026, 12, 18), False, (3, 6)) == []


def test_pago_nunca_gera_acao():
    venc = date(2026, 12, 20)
    for dia in (date(2026, 12, 17), venc, date(2026, 12, 23), date(2026, 12, 26)):
        assert ca.acoes_pagamento(venc, dia, True, (3, 6)) == []


def test_proposta_idempotente():
    assert ca.propor("5511", "falta", "oi", "falta:5511:2026-W50")
    assert not ca.propor("5511", "falta", "oi", "falta:5511:2026-W50")


def test_chave_desligada_nao_envia(monkeypatch):
    monkeypatch.setattr(config, "CONTATO_ATIVO_ENVIO", False)
    ca.propor("5511", "falta", "oi", "k1")
    with mock.patch.object(ca.whatsapp, "enviar_texto", new=mock.AsyncMock()) as envio:
        assert asyncio.run(ca.enviar_pendentes()) == 0
        envio.assert_not_called()
    with db.conexao() as c:
        assert c.execute("SELECT status FROM contato_ativo").fetchone()[0] == "proposta"


def test_chave_ligada_envia_e_marca(monkeypatch):
    monkeypatch.setattr(config, "CONTATO_ATIVO_ENVIO", True)
    ca.propor("5511", "falta", "oi", "k2")
    with mock.patch.object(ca.whatsapp, "enviar_texto", new=mock.AsyncMock()) as envio:
        assert asyncio.run(ca.enviar_pendentes()) == 1
        envio.assert_awaited_once_with("5511", "oi")
    with db.conexao() as c:
        assert c.execute("SELECT status FROM contato_ativo").fetchone()[0] == "enviada"
    # segunda rodada não reenvia
    with mock.patch.object(ca.whatsapp, "enviar_texto", new=mock.AsyncMock()) as envio:
        assert asyncio.run(ca.enviar_pendentes()) == 0
        envio.assert_not_called()


def test_presenca_registra_uma_vez_por_dia():
    from bot import presenca
    assert presenca.registrar("5511", "aluno", date(2026, 12, 14), datetime(2026, 12, 14, 8, 0))
    assert not presenca.registrar("5511", "dono", date(2026, 12, 14), datetime(2026, 12, 14, 9, 0))
    assert presenca.datas_presentes("5511") == [date(2026, 12, 14)]


def test_presenca_origem_invalida():
    import pytest as _p
    from bot import presenca
    with _p.raises(ValueError):
        presenca.registrar("5511", "outro", date(2026, 12, 14))


def test_falta_usa_presencas_registradas():
    from bot import presenca
    presenca.registrar("5522", "dono", date(2026, 12, 16), datetime(2026, 12, 16, 8, 0))
    presentes = presenca.datas_presentes("5522")
    assert not ca.faltou_semana([date(2026, 12, 14), date(2026, 12, 16)], presentes, SEG)
    assert ca.faltou_semana([date(2026, 12, 14)], presenca.datas_presentes("5533"), SEG)
