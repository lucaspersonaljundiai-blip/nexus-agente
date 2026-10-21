# NEXUS — autorização de operador e pausa de emergência para demonstração (21/10/2026)

Base: PR #12, com 1.691 testes aprovados. Esta entrega é um experimento **offline e somente com clínicas fictícias**. O NÁUTILOS permanece intocado.

## 1. Segurança

Novo `nexus_adaptacao/operator_demo_access.py`: concessões HMAC por clínica, papel e operação, com validade limitada, nonce único e comparação de assinatura. O proprietário pode alterar a pausa; proprietário/gestor podem apenas revisar a demonstração fictícia. A emissão só deve ocorrer após autenticação real do operador por um sistema confiável — **o módulo não autentica pessoas nem substitui MFA, OAuth ou controle de acesso do servidor**. Não inserir tokens em logs.

A pausa local está em SQLite, isolada por `clinic_id`. Clínica não cadastrada está **pausada por padrão**. A pausa pode ser habilitada e retomada apenas com concessão `manage_pause` do proprietário. O estado sobrevive a reinício. A função `guarded_fictional_preflight` verifica concessão `review_demo` e pausa antes de chamar a simulação de cinco frentes.

## 2. Atendimento / agenda

A revisão autorizada mantém seleção em etapas, sem confirmar reserva; em pausa de emergência a demonstração nem inicia. O briefing do profissional continua separado e limitado **exclusivamente** a motivo da consulta, primeira consulta ou retorno, e existência/quais exames. Nenhuma alteração na agenda real.

## 3. Integrações

O controle é **política local de demonstração**, não servidor autenticado em produção. Conectar Meta WhatsApp e Google Agenda reais requer identidade autenticada, sessão revogável, banco transacional, segredos guardados, webhook validado, saga de gravação e confirmação final independente.

## 4. Cobrança

A camada protege a exibição do pré-piloto. Não envia fatura, conta paciente ou altera contrato. O preflight já existente recusa orçamento incompatível com premissas e simula impactos de mensagens sobre os custos mantendo a cobrança por clínica e pacientes únicos atendidos.

## 5. Captação

Mesmo um operador com concessão válida não consegue liberar demonstração comercial sem permissão do contato empresarial, diagnóstico, estágio compatível e margem viável. A autenticação fictícia não envia convite; o funil mantém prova de consentimento B2B como obrigação externa.

## Testes e limitações

`tests/test_operator_demo_access.py` acrescenta 32 cenários de autenticação de **concessões fictícias**, permissões por papel, clínica cruzada, expiração, chave adulterada, pausa persistente, concorrência local, isolamento e pré-piloto comercial. A contagem acumulada só será confirmada após CI.

A pausa é verificada antes da **simulação somente de leitura**. Não garante uma interrupção instantânea de operações distribuídas em andamento; quando for implementado o backend de produção, os componentes de escrita/envio devem verificar pausa em transação própria e interromper filas de saída. O relógio e a custódia da chave deverão pertencer ao servidor confiável. A possibilidade de emitir `issue_mock_operator_grant` diretamente a partir de código com acesso ao segredo demonstra que este módulo **não prova identidade**.

Não mesclar automaticamente, contratar recursos pagos, alterar calendário real, armazenar contatos reais nem liberar qualquer um dos nove gates de produção.
