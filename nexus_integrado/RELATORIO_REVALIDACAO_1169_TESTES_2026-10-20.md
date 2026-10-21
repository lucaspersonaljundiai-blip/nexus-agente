# NEXUS — Relatório da entrega: revalidação de retomada

**20 de outubro de 2026 | Situação: protótipo local, sem integração de produção.**

## Base e resultado

- Versão de origem: `Assistente_NEXUS_Revisao_Incidentes_1147_Testes_2026-10-20.zip`.
- **22 testes novos**, sem remoção das suítes anteriores.
- **1.169 testes aprovados:** 231 históricos e 938 da aplicação atual.
- Testes atuais verificados em quatro conjuntos separados: **340 + 197 + 181 + 220 = 938**, todos com `OK`. Testes históricos: **231, `OK`**.
- Tentativas de rodar toda a suíte em comando único foram interrompidas pelo tempo limite desta sessão. Por isso, o resultado final se baseia nos quatro conjuntos completos mais a execução histórica independente, todos registrados em `EVIDENCIAS_REVALIDACAO_1169.json`.

## Melhorias incluídas

1. Registro transacional, permanente e isolado por clínica da obrigação de reconferir o calendário quando o serviço usa a barreira Google tipada.
2. Revalidação completa no próprio comando `safety_resume`, com leitura de todos os calendários, cobertura das vagas futuras, checagem de escopo e da integridade local, tudo antes da transição para `running`.
3. Recusa de snapshots com `fetched_at` anterior à abertura da pausa, inclusive quando estariam dentro da janela usual de validade de 2 minutos.
4. Persistência da proteção mesmo quando o aplicativo reinicia sem o leitor Google configurado: em vez de liberar, bloqueia com `OperationsPaused`.
5. Proteção de migração quando existe bloqueio `google:` remanescente de versão antiga, mesmo sem o novo cadastro de política.
6. Em falha, transação de retomada revertida, pausa e incidente mantidos abertos; sem exposição de tokens e sem envio de mensagens.
7. Nenhuma modificação no NÁUTILOS; sem alterações reais no Google Agenda, WhatsApp ou clínicas.

## Próximos bloqueios para implantação real

Conectar OAuth Google em ambiente de teste por clínica, criar isolamento das credenciais, implementar transporte oficial de mensagens com consentimento, acordos de proteção de dados LGPD, autenticação de produção, filas externas e fencing, reconciliação Google/SQLite, backup/restauração, testes de falhas operacionais e monitoramento. **Não abrir o sistema a pacientes reais antes dessa validação.**

Leia `README_REVALIDACAO_RETOMADA.md` para regras exatas, como reproduzir os testes e limites.
