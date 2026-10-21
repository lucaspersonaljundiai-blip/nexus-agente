# Continuação para Work — integrar painel do Assistente NEXUS

Trabalhe no **Assistente NEXUS para Clínicas de Atendimento Especializado**, independentemente da especialidade. Use este pacote como fonte complementar verificável e preserve o motor original v0.9 caso o arquivo histórico possa ser extraído. Não recrie funcionalidades existentes sem análise. Não toque no projeto NÁUTILOS.

1. Extraia o pacote e execute `python -m unittest discover -s tests -q` dentro de `assistente_nexus_multiespecialidades`. A suíte atual tem 262 testes confirmados no pacote novo.
2. Inspecione `nexus_adaptacao/dashboard.py`, `demo_painel.py` e `painel_template.html`. Abra `painel_nexus_demo.html` para visualizar o protótipo offline.
3. Se conseguir acessar o código original v0.9 (guardado na pasta Projeto Nexus no ChatGPT), compare interfaces, preserve testes e integre incrementalmente; reporte separadamente quantos testes históricos foram executados.
4. Projete backend multi-tenant, por clínica/unidade/profissional, com permissões por usuário, isolamento de informações e retenção mínima sob LGPD. Nunca exponha pacientes, contatos ou notas clínicas no HTML público.
5. Substitua os registros artificiais por agregações confiáveis de ações persistidas e confirmadas de forma transacional. Faça a correspondência das operações de antecipação, novo encaixe e cancelamento com eventos auditáveis de referência. Evite contar uma antecipação como novo atendimento.
6. Para números financeiros, distinguir cobrança prevista, cobrança realizada, custos e eventual margem. Dados do pacote são hipóteses; nunca apresente R$ ilustrativo como valor comprovado.
7. Conecte primeiramente à agenda **NEXUS — TESTES** usando OAuth da aplicação (não sessão do ChatGPT), permissões mínimas e apenas leitura. Requerer autorização explícita do responsável antes de qualquer gravação em calendário externo. Nenhum WhatsApp real sem opt-in e webhook verificado.
8. Adicione autenticação, autorização, testes de acesso cruzado entre clínicas, proteção contra duplicatas, reconciliação, revalidação de ETag, observabilidade, limites de envio e tolerância a indisponibilidade.
9. Faça testes de ponta a ponta com compromissos fictícios, apresente relatório de erros e aprovações necessárias. Não contratar nada pago nem modificar agendas pessoais sem confirmação específica.

Este pacote **não** é um serviço autônomo hospedado nem sistema liberado para pacientes reais.
