# Assistente NEXUS para Clínicas de Atendimento Especializado

O protótipo preservado em `nexus_integrado/` foi atualizado para a rodada de 10 frentes.

**Última regressão local verificada:** 1.434 testes (1.203 atuais + 231 históricos), em grupos sem sobreposição, conforme `nexus_integrado/RELATORIO_10_FRENTES_1434_TESTES_2026-10-20.md`.

**Estado:** sistema **offline**, não apto a atender pacientes reais. WhatsApp Meta e Google Calendar não estão conectados em produção; 9 gates técnicos e autorização humana ainda pendentes.

## Executar os testes

```bash
cd nexus_integrado
python run_tests.py
# Para ambientes com limite de tempo, executar separadamente:
python run_test_shard.py 0  # até 4, sem sobreposição
python -m unittest discover -s . -p 'teste*.py' -q
```

Leia `nexus_integrado/docs/RODADA_2_10_FRENTES_2026-10-20.md`.

**Nenhuma implantação, faturamento, atendimento real ou alteração no NÁUTILOS foi realizada por este pacote.**
