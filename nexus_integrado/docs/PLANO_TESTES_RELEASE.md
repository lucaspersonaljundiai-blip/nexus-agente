# Evidências de teste e critérios de release

O número original 1.321 é uma **soma de cobertura documentada**, não substitui nova execução integral. Esta entrega adiciona testes isolados em `tests/test_ten_workstreams.py`; registrar a saída do comando de teste e a contagem realmente observada.

## Comandos

```bash
cd nexus_integrado
python -m unittest discover -s tests -p 'test_ten_workstreams.py' -q
python -m unittest discover -s tests -p 'test_billing.py' -q
python demo_ten_workstreams.py
```

Regressão completa deve incluir `python run_tests.py`, cobrindo todos os `teste*.py` históricos e `tests/test*.py` modernos. Limite de tempo do executor deve ser tratado com shards documentados (somatórios sem contagens repetidas), sem declarar regressão integral quando não concluída.

## Negativos não negociáveis

1. Dois cliques em momentos separados; sem o segundo, 0 agendamentos.
2. Google indisponível/ocupado; revalidação falha, nenhum sucesso falso.
3. Clique entre clínicas/profissionais/pacientes trocados: rejeição.
4. Webhook Meta sem assinatura ou com status atrasado: rejeição/estado monotônico.
5. Identidade de paciente repetida em várias mensagens: uma unidade de cobrança/mês.
6. Apenas mensagem recebida ou lembrete: zero cobrança.
7. 2 antecipações, 1 nova consulta: ganho incremental de **1**, não 3.
8. Entrega ambígua após queda: quarentena e revisão, nunca replay cego.
9. Briefing permanece estritamente com três campos, sem contatos ou histórico.
10. Variação de número de profissionais não altera mensalidade da clínica.
11. Atestar backup/restauração e isolamento antes de qualquer piloto real.
12. Revisar termos comerciais, fraude, contestação e custos reais antes de faturar.

**Proibido** rotular demonstrador offline como pronto para clínicas reais.
