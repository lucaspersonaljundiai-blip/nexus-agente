# NEXUS — Relatório da etapa Google Agenda, leitura conservadora

Data: 20/10/2026. **Simulação local com dados fictícios.**

## Base aproveitada

Pacote `Assistente_NEXUS_Integridade_Retry_798_Testes_2026-10-20.zip`, previamente aprovado com 798 testes (231 históricos + 567 atuais). Não houve reescrita do motor de cascata, da interface, do módulo de consentimento nem do banco. O projeto NÁUTILOS não foi modificado.

## Componentes desenvolvidos

1. `nexus_adaptacao/google_gate.py`: barreira transacional de leitura para calendários múltiplos. Cada par profissional/unidade deve ter calendário separado e explicitamente configurado. Lê todos os snapshots antes de substituir bloqueios; ausência de cobertura, leitura parcial ou inválida, idade inadequada, escopo incorreto e eventos duplicados provocam erro e rollback. Bloqueios ICS/manual permanecem; os antigos bloqueios Google são reconciliados por substituição da fotografia completa.
2. `nexus_adaptacao/integrated_google.py`: helper `make_historical_scope_reader`, que conecta a barreira ao leitor OAuth v0.9 com **escopos somente leitura** e janela limitada, quando houver credenciais autorizadas no computador/hospedagem. Não se forneceu nem utilizou credencial Google nesta etapa.
3. `nexus_adaptacao/integrity.py`: adicionalmente sinaliza colisão entre consulta local e bloqueio externo por profissional/recurso, sem expor dados pessoais. A política existente de impedir confirmações locais diante de inconsistências passa a abranger essa classe de colisão.
4. `demo_google_gate.py`: demonstração offline de duas agendas, enquete por horário e compromisso externo criado depois de a opção aparecer; nova leitura impede o aceite.
5. Testes `test_google_gate.py` e `test_google_gate_integration.py`: verificam múltiplos calendários, durabilidade, isolamento por clínica, rollback, revalidação no clique, recusa de escopo de escrita e casos de falha.

## Verificação

Comandos: `python demo_google_gate.py` e `python run_tests.py` na pasta `nexus_integrado`. A suíte inclui todos os testes anteriores. **Resultado: 836 testes aprovados, sendo 231 históricos e 605 atuais (38 testes novos nesta etapa).** Ver `RESULTADO_GOOGLE_GATE_TESTES.txt` para a transcrição da execução. Avisos ResourceWarning de conexões SQLite de alguns testes existentes podem aparecer, mas não causaram falha nas asserções.

## Limitações e próximos trabalhos prioritários

O NEXUS **não escreve na agenda Google**, nem confirma agendamento externo nem envia mensagens. O leitor Google foi exercitado com respostas HTTP e credenciais inteiramente fictícias. Conectar OAuth/agenda exclusiva de testes exige configuração autorizada. A leitura é conservadora, não protege contra corrida que aconteça entre o último GET e uma escrita futura; a futura gravação exige controle de concorrência, ETag, rechecagem/compensação e reconciliação de eventos recorrentes. O mecanismo atual sinaliza possíveis eventos espelhados de agendamentos locais como colisões e exige reconciliação humana até que os vínculos de IDs estejam implementados. O piloto local não é compatível com atendimento real nem com SLA 24h. Ainda faltam hospedagem e LGPD completos.
