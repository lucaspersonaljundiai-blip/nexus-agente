# Assistente NEXUS para Clínicas de Atendimento Especializado

Código existente preservado em `nexus_integrado/`, importado do pacote WhatsApp Sandbox de 1.231 testes (20/10/2026).

O total de testes é o resultado documentado no pacote de origem; não foi repetido nesta importação.

## Estado operacional
- Google Agenda NEXUS — TESTES: leitura confirmada pelo conector do ChatGPT; não equivale a OAuth do servidor NEXUS.
- WhatsApp: sandbox offline, sem mensagens reais ou webhook publicado.
- Render: conta conectada; aplicação ainda não implantada.
- NÁUTILOS não faz parte deste repositório.

## Execução local
Python 3.11+. Consulte os arquivos em `nexus_integrado/`.

## Integração contínua
Workflow manual `NEXUS — validação offline`, sem credenciais e sem disparo automático na importação. Não é evidência de integração externa.

## Próximos passos
1. Preparar entrada HTTP adequada à hospedagem e persistência compatível; não expor diretamente o servidor de demonstração.
2. Configurar OAuth próprio de leitura restrita à agenda NEXUS — TESTES.
3. Configurar Meta oficial, webhook e adaptador inbound de botões.
4. Validar fluxo fictício ponta a ponta; solicitar autorização específica antes de escrever no Google Agenda.

Adaptação de código e novos testes ficam delegados ao ChatGPT convencional conforme divisão de trabalho; Work executa configurações externas e implantação.
