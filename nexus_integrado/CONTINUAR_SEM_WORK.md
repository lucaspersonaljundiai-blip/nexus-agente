# NEXUS — continuidade sem modo Work (20/10/2026)

Este pacote é uma **cópia incremental do protótipo local** e não modifica o original na Biblioteca. Nenhum paciente real, WhatsApp ou Google Agenda foi usado.

## Incremento desta etapa
- `nexus_adaptacao/briefing_view.py`: cria resumo para o profissional e seis abas do painel a partir do **mesmo banco SQLite de demonstração** do histórico.
- Se faltam motivo da consulta ou informação sobre exames, devolve as perguntas para o atendimento obter as respostas. Se a pessoa diz apenas "sim", pede **quais exames**. O agendamento não é cancelado.
- Resumo curto mostra somente motivo, primeira consulta/retorno e exames (além da referência e data da consulta). Os históricos de cancelamento, remarcação e observações ficam nas abas.
- Exames pretendidos não são tratados como exames efetivamente entregues; anotações profissionais de consultas anteriores não são expostas no resumo curto.
- Histórico completo não soma uma remarcação como novo atendimento.
- Somente perfil `clinician` obtém o resumo e o painel; outra clínica não pode acessar o agendamento.
- `tests/test_briefing_view.py`: 10 novos testes unitários, executados e aprovados nesta etapa.
- `demo_briefing_integrado.py`: demonstra dados fictícios e gera JSON.

## Como testar

Na pasta `assistente_nexus_multiespecialidades`:

```bash
python -m unittest discover -s tests -p 'test_briefing_view.py' -v
python -m unittest discover -s tests -p 'test_patient_history.py' -v
python demo_briefing_integrado.py
```

**Ainda não implementado**: envio pelo WhatsApp, links de acesso reais, autenticação multiusuário segura para produção, assinatura da mensagem, registro individual do autor das notas, painel web consumindo este novo módulo, agenda Google em execução real, hospedagem contínua. A suíte completa deve ser novamente verificada em ambiente estável. O repositório privado não foi atualizado nesta etapa.

O SQLite do protótipo não tem proteção suficiente para dados reais de saúde; não expor o servidor à internet. Para a aplicação real, exigir autenticação forte, permissão por profissional/paciente, criptografia, logs não sensíveis e adequação à LGPD.
