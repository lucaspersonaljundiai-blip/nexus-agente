# NEXUS — Escopo seguro de uma única vaga recuperada

Data de desenvolvimento: 21/10/2026. Base: PR #23, **1.965 testes offline aprovados**.

## Defeito identificado e corrigido

A pré-verificação `assess_fictional_patient_offer` passou a exigir confirmação durável de cancelamento no PR #23, mas o menu ainda utilizava a **fotografia inteira** fornecida pelo chamador. Dessa forma, se a fotografia incluísse outros horários já ocupados no motor local, a oferta de recuperação poderia mostrar essas opções como disponíveis. A confirmação da vaga A não validava a vaga B.

**Correção:** quando `request_kind='cancelled_slot'`, exigir `CancelBridge.status == confirmed` no SQLite da mesma clínica, checar correspondência de vaga/profissional/início/fim e disponibilidade atual, e **restringir a fotografia usada pelo menu à vaga recuperada comprovada**. As outras opções não são implicitamente autorizadas.

Se o paciente escolher um dia ou horário que não corresponda à vaga recuperada, o sistema retorna bloqueio explícito `selected_preference_has_no_mock_slots`, sem menu ou falso sinal de oferta. O bloqueio também vale para novas consultas se o filtro por dia/hora não encontrar nenhuma vaga.

## Relação com as cinco frentes

1. **Segurança** — verificação por origem, isolamento de clínica e proibição de divulgar opções sem lastro na agenda durável.
2. **Agendamento/cancelamentos** — somente a vaga efetivamente liberada aparece como *vaga recuperada*. Se o paciente quiser outras alternativas, elas precisam ser obtidas pela trilha normal com revalidação específica; o sistema não inventa opções extras. A decisão fictícia nunca confirma.
3. **Integrações** — a origem comprovada nesta rodada ainda é o calendário **mock**, não Google. A fotografia externa pode tornar-se obsoleta depois da verificação; uma integração real precisa de nova leitura, identidade, bloqueio contra conflitos e segunda confirmação no instante da gravação.
4. **Custos/cobrança** — continuam em vigor teto interno por clínica e quarentena de envios incertos. Nenhuma cobrança por mensagem/profissional e nenhum paciente faturável é criado por uma prévia de enquete.
5. **Captação B2B** — demonstração de cancelamento seguro e recuperação de horário com dados fictícios, sem afirmar ocupação real, venda ou aumento de receita verificado.

## Testes novos

- Menu "sem preferência" não contém vaga B quando somente A foi liberada.
- Prioridade de dia/horário limita opções ao dia e ao horário comprovados.
- Escolhas de outro dia/horário retornam bloqueio, não uma oferta.
- Mesmo que B já esteja ocupada localmente, ela não é exposta na prévia de recuperação de A.
- A prévia não cria agendamentos nem pacientes faturáveis, exige confirmação separada e conserva a política de orçamento.
- Sem correspondência para escolha de dia/horário em uma consulta nova, `fictional_options_may_be_displayed=False`.

Testes: `tests/test_confirmed_vacancy_preflight.py` (+11); `tests/test_five_fronts_operational_gate.py` (+2). Nenhum envio, evento Google, contrato, fatura ou serviço público alterado. NÁUTILOS intocado.

Não promover automaticamente à `main` nem afirmar implantação ou conexão real. O controle continua restrito ao sandbox fictício.
