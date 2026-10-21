# Assistente NEXUS — continuação: adaptador simulado de status WhatsApp

**Data:** 20/10/2026. **Natureza:** desenvolvimento e testes *offline*. **Projeto NÁUTILOS intocado**.

## Versão de origem e preservação

A etapa parte do pacote `Assistente_NEXUS_Recuperacao_Entrega_1210_Testes_2026-10-20.zip`, incluindo todos os módulos históricos e os fluxos de segurança/recuperação. Alterações foram **aditivas**: `nexus_adaptacao/whatsapp_sandbox.py`, `tests/test_whatsapp_sandbox.py`, `demo_whatsapp_sandbox.py` e documentação. Não houve operação externa nem modificação de agendas ou contas reais.

## O que funciona em demonstração

1. **Handoff simulado transacional:** somente uma oferta existente, com lease vigente, consentimento válido e clínica em execução pode ser marcada com identificador falso `mock.wamid.*`. O ACK da fila e o registro fictício ficam no mesmo commit SQLite; replays do mesmo lease não duplicam o registro.
2. **Validação de webhook assinado:** HMAC-SHA256 sobre *bytes originais* com comparação em tempo constante. Assinatura ausente, adulterada ou inválida é rejeitada antes de acessar o banco.
3. **Separação por clínica e canal:** o `phone_number_id` configurado tem de corresponder ao da notificação; IDs desconhecidos e de outras clínicas são recusados, com lote atômico.
4. **Status idempotente:** confirmações assinadas duplicadas são reconhecidas, estados `sent`, `delivered`, `read` são monotônicos no simulador e atualizações atrasadas não retrocedem o estado. `failed` é tratado conservadoramente no ambiente fictício.
5. **Privacidade:** não grava nomes, telefones, mensagens, conteúdo de exames ou de consultas no livro de recibos; segredos permanecem apenas na memória da instância. Mensagens de pacientes recebidas num webhook são explicitamente rejeitadas, não interpretadas.
6. **Demonstração reproduzível:** `python demo_whatsapp_sandbox.py` executa entrega simulada, webhook assinado, duplicata e reordenação, sempre com `messages_sent=0` e `external_provider_called=false`.

## Testes executados

| Conjunto | Quantidade | Estado |
|---|---:|---|
| Base histórica (`teste*.py`) | 231 | OK |
| Atual (todos os `test*.py` do diretório `tests`) | 1.000 | OK |
| Total | **1.231** | **OK** |

São **21 testes novos** relativos à versão 1.210. Na regressão por quatro grupos, os atuais foram 280 + 237 + 212 + 271 = 1.000. Além disso, a saída de `python run_tests.py` registra `Ran 231 tests / OK` e `Ran 1000 tests / OK`. Um retorno do invocador do ambiente excedeu o limite depois que os dois comandos concluíram e gravaram o resultado; os registros persistentes mostram ambos concluídos. O teste da bateria 4 também foi repetido integralmente de forma explícita, com `Ran 271 tests / OK`. Nenhum teste de integração Meta real foi executado.

## Limitações — essenciais antes de implantação

- **Não existe envio WhatsApp real, callback HTTPS publicado, tokens oficiais ou mensagens de pacientes processadas**; só há adaptação de *status* via fixtures locais assinadas. Os IDs `mock.wamid.*` não são IDs do Meta.
- O ACK local continua sem comprovar envio, aceitação ou leitura externa. A hipótese de exactly-once não foi demonstrada no provedor real.
- Não há infraestrutura de produção, autorização de canal por cada clínica, autenticação de pacientes, tratamento de botões de WhatsApp, fila distribuída, reconciliação externa, gestão operacional de segredos, limitação por templates ou piloto autorizado.
- Integração Google Agenda real e controles de LGPD, criptografia, backup, observabilidade e segregação de credenciais permanecem necessários.
- Os limites do simulador (janela de 72 horas, `failed` terminal, formatos simulados de ID) não devem ser copiados sem revisão da documentação/contrato atual do provedor.

**Próxima prioridade:** preparar o fluxo inbound de respostas por botões para o agendamento protegido, com autenticação do paciente e correspondência à oferta, sem habilitar mensagens externas até autorização específica. Em paralelo, preparar a integração Google OAuth segregada para agenda de testes. 
