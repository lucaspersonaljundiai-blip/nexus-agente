# NEXUS — Recuperação fictícia de vagas: continuidade das cinco frentes

Data: 21/10/2026. Continuação **em rascunho**, baseada no PR #17 (último CI documentado: 1.822 testes offline). Este incremento precisa passar por CI na própria branch antes de atribuir um novo total.

## Objetivo prático

Além do percurso de agendamento iniciado pelo paciente, apresentar um segundo benefício fundamental do NEXUS: **uma consulta cancelada pode gerar oportunidade de antecipação**. A demonstração pública só ilustra como a preferência da pessoa mudaria a sequência de escolhas. Não representa vagas reais e **não executa o algoritmo de preenchimento de agenda**.

O percurso começa na página /simulacao/clinica e segue para /simulacao/vaga, por link estático. Há três alternativas:

1. **Preferência pelo dia:** escolher Dia A ou Dia B e receber horários de exemplo 09h/14h daquele dia.
2. **Preferência pelo horário:** escolher 09h ou 14h e receber dias ilustrativos com aquela hora.
3. **Sem preferência:** ver as quatro combinações fictícias.

A conclusão é **revisão**. Ela não faz convite de antecipação e nunca significa confirmação de nova data.

## Avanços coordenados nas cinco frentes

### Segurança e estabilidade
- Somente páginas HTML estáticas da lista permitida; sem formulário, JavaScript, sessão, banco, parâmetros ou novos endpoints de mutação.
- O servidor hosted_demo.application mantém bloqueio de POST, PUT, PATCH e DELETE; recusa URL com query; protege cache, frame, indexação e CORS.
- Novos testes cobrem os doze caminhos ilustrativos e a imutabilidade da fixture.
- O script check_demo_release.py inspeciona todas as rotas geradas e preserva a configuração segura do Blueprint; a branch explicitamente referenciada pelo YAML é esta branch candidata, não main.

### Atendimento e agenda
- A demonstração agora cobre **cancelamento → oportunidade hipotética → preferência por dia/horário → opções → revisão não confirmatória**.
- Em produção, o processo exigirá: cancelamento confirmado, releitura da agenda autorizada, identificação de público elegível, permissão de contato, oferta com validade e confirmação explícita em fase separada; prevenção transacional de dupla reserva.
- Nenhum desses passos de produção é alegado como realizado ou verificado por esta demonstração.

### Integrações e implantação
- Mantido o único serviço Render free optativo, com implantação manual e nenhum banco, disco, segredo ou auto-deploy.
- O Blueprint continua sendo render-demo-sandbox.yaml, não render.yaml.
- Não foi efetuada implantação nem solicitado novo acesso Meta, Google ou Render. A autorização de workspace e repositório privado continua pendente.

### Cobrança e controle de custos
- O percurso de antecipação **não conta como novo paciente faturável**, não envia mensagens e não altera a assinatura.
- Modelo em estudo: cobrança única por clínica, franquia mensal de **pacientes únicos atendidos pelo assistente**, mesmo se não agendarem, e excedentes por paciente; custos por mensagem/tokens permanecem internos.
- Não há tarifário oficial, fatura ou projeção de retorno garantida.

### Captação de clientes
- A jornada é **material de demonstração B2B**, com exemplo de preenchimento de ociosidade, sem pedir dados de clientes, coletar leads ou disparar abordagem.
- Contato com clínicas depende de consentimento/autorização e critérios comerciais separados.

## Verificação

- cd nexus_integrado && python -m unittest discover -s tests -p 'test_fictional_vacancy_journey.py' -v
- cd nexus_integrado && python -m unittest discover -s tests -p 'test_hosted_demo_journey.py' -v
- cd nexus_integrado && python scripts/check_demo_release.py
- cd nexus_integrado && python scripts/run_test_shards.py

O gate de release deve incluir 26 caminhos de jornada (14 anteriores + 12 novos), além de /, /style.css, /robots.txt, /healthz, /api/demo e /api/overview, totalizando 32 rotas HTTP testadas. **Executar e verificar, não inferir aprovação.**

## Regras de entrega

Não mesclar automaticamente main. Não ligar dados reais nem implantar em hospedagem sem autorização confirmada. Nunca divulgar como recuperação efetiva de consultas, receita real, integração Meta/Google ou piloto aprovado. Não alterar o projeto NÁUTILOS.
