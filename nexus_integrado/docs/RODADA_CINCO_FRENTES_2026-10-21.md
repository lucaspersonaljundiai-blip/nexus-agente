# NEXUS — rodada coordenada de cinco frentes (21/10/2026)

**Estado:** protótipo offline, somente dados fictícios, **não pronto para pacientes reais**.
Branch incremental derivada de `integracao/10-frentes-1364-20261020` (PR #7). A demonstração isolada da hospedagem permanece no PR #8, separado.

## Entregas efetivas

1. **Segurança:** `coordinate_fictional_demo` recusa calendário de clínica diferente, agenda revogada, origem vencida, alegação de Google real e orçamento sem marcadores explícitos de simulação. Não há qualquer entrada de identidade do paciente e o resultado deixa a autorização de produção como falsa. Autenticação real de operador continua não comprovada.
2. **Atendimento e agenda:** reaproveita o contrato de vagas futuras, escolha inicial por enquete e necessidade de nova leitura e segundo clique. Se a agenda fictícia estiver vazia, impede sugerir demonstração com horários inexistentes. Não cria nem cancela consultas.
3. **Integrações:** demonstração restrita a `offline_mock`, verificando a configuração de agenda informada pelo chamador. **Não** interpreta `read_scope_attested` como OAuth Google. WhatsApp/Google reais ainda dependem de credenciais de teste e infraestrutura autorizada.
4. **Cobrança/custos:** exige orçamento oriundo de simulação com revisão humana e sem fatura, cobra conceitualmente uma assinatura por clínica, e impede recomendação comercial direta quando o cenário excede teto de custo. Tarifas/preços não foram validados.
5. **Captação de clínicas:** `pilot_decision.py` agora impede recomendar prospecção para lead desqualificado ou cliente já contratado, mesmo se flags antigas de permissão e prontidão estiverem verdadeiras. Sem envio de contato.

Arquivos: `nexus_adaptacao/five_fronts_demo.py`, `nexus_adaptacao/cost_stress.py`, `tests/test_five_fronts_demo.py`, `tests/test_cost_stress.py`, correção pontual em `nexus_adaptacao/pilot_decision.py`.

**Estresse de custos:** um simulador adicional compara a mesma franquia de pacientes com uso normal versus elevado de mensagens, sem variar a receita cobrada da clínica. Um cenário de custo elevado exige revisão financeira; o preço oficial continua não definido.

## Validação

- **27 novos testes direcionados**, cobrindo os cinco tópicos, condições terminais de leads e simulação de pico de custos. **CI remoto aprovado: 1.579 testes** sem sobreposição (1.552 base + 27 novos), em seis grupos. Evidência: https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/39572220938 (log do job 119128966471, passed=true, total_tests=1579).
- Base anterior comprovada em PR #7: 1.552 testes remotos aprovados.
- Caso o CI do novo PR não rode automaticamente, testar de forma direcionada:
  `cd nexus_integrado && python -m unittest discover -s tests -p 'test_five_fronts_demo.py' -v` e `python -m unittest discover -s tests -p 'test_cost_stress.py' -v`
- Antes de mesclar, rodar a regressão sobre o commit proposto e revisar segurança com outros módulos do sistema.
- Não alterar NÁUTILOS ou usar pacientes, telefones, credenciais ou reais.

## Próximas dependências, em ordem

1. **Render:** conceder ao Render acesso GitHub apenas ao repositório privado `nexus-agente`; implantar somente o servidor fictício, isolado, do PR #8 depois de revisão. Não publicar o repositório.
2. **Servidor de teste:** autenticação real por clínica, armazenamento seguro de segredos, política de logs sem dados sensíveis, backup/restauração e alerta operacional.
3. **Google Agenda:** OAuth do aplicativo por clínica, calendário NEXUS — TESTES, leitura completa e reconciliação, depois escrita autorizada em sandbox sob confirmação explícita.
4. **WhatsApp Meta:** app/sandbox oficial e webhook HTTPS autenticado, testes de assinatura/replay, opt-in e entrega. Nenhum disparo para contato real antes de consentimento e aprovação.
5. **Produto/negócio:** validar custo por paciente único efetivamente atendido, franquia por clínica, excedentes e estimativas conservadoras. Para captação, criar material de demonstração com dados artificiais e critérios de elegibilidade — sem abordagem automática.

**Critério de conclusão:** os nove controles de `pilot_readiness.GATES` continuam pendentes de evidência externa; nem os testes offline nem este plano autorizam produção. Nenhuma implantação, mensagem real ou cobrança foi executada nesta rodada.
