# Ensaio completo pelo WhatsApp pessoal — NEXUS/NIA

Pedido do responsável em 14/11/2026: simular a experiência completa de agendamento pelo seu próprio WhatsApp, incluindo voz, texto, botões e os requisitos já combinados. Este documento prepara o ensaio; não atesta que os recursos estejam disponíveis.

## Estado comprovado

- WhatsApp pessoal → webhook assinado → PostgreSQL: mensagem literal NEXUS TESTE recebida às 00h12min45s, com uma inserção e uma reentrega deduplicada. Serviço ativo é estritamente receptor, commit bf5dcfcb9af32a3a4aa742ac5d5cd58b8c0384c9.
- READ do Google Calendar pelo NEXUS comprovado.
- WRITE comprovado separadamente por um único evento técnico fictício, com renovação do token, GET de reconciliação e inspeção do banco. A autorização desse evento foi consumida; não é autorização geral de agendamento.
- Nenhuma resposta automática da NIA, interpretação de áudio ou reserva iniciada pelo WhatsApp foi comprovada nesta rodada.

## Lacunas encontradas no código e na infraestrutura

1. O host ativo test_inbound_public_wsgi só admite as configurações do receptor. Seu contrato proíbe que esse processo receba credenciais de envio, operador ou Agenda. Não habilitar o atendimento colocando flags/segredos nele: é necessário montar e validar o host integrado já existente com seus controles próprios.
2. family_supervised_host e os componentes de agendamento existem, mas o host integrado não é o implantado no canal ativo. START autenticado, políticas de operação, configuração da clínica/serviço/horários, autorização do participante, prazo e envio precisam ser verificados em conjunto.
3. A issue #212 especifica voz+texto+botões, reconhecimento/transcrição, TTS/cache e fallback. Continua aberta, sem implementação operacional identificada. A busca de branches por audio não retornou resultados; isso não prova ausência absoluta de todo código de áudio, mas não há evidência de um caminho implantado.
4. PR #222 descreve aviso ao profissional depois da aceitação da confirmação do paciente. Isso, isoladamente, não comprova o requisito de aceite do profissional antes de enviar a confirmação ao paciente. Validar essa diferença antes do ensaio.
5. Remarcação/cancelamento e recuperação possuem ensaios com provedores simulados; ainda faltam provas reais neste canal. O limite documentado de primeira alteração e a corrida com alterações externas na Agenda devem ser tratados como limitações, não ocultados.
6. Nenhum provedor ou saldo atual de transcrição/TTS foi verificado. Não contratar, ativar IA paga ou consumir créditos para voz sem verificar o orçamento já aprovado e os limites aplicáveis.

## Roteiro de aceite preparado

| Etapa | Ação do testador | Prova exigida |
|---|---|---|
| 1 | Iniciar atendimento no WhatsApp pessoal autorizado | Saudação NIA por texto e áudio no aparelho; correlação de envio/entrega |
| 2 | Informar por áudio que deseja consulta odontológica fictícia | Interpretação correta; pedir esclarecimento em caso de incerteza; nenhum agendamento ainda |
| 3 | Responder motivo fictício, primeira consulta/retorno e exames fictícios | Exatamente os três campos combinados, sessão isolada e nenhum dado clínico real |
| 4 | Solicitar horários | READ atual e opções válidas da configuração de testes; evento técnico já existente deve ocupar seu horário |
| 5 | Escolher opção por botão ou texto | Seleção não confirma reserva; prazo da oferta explícito |
| 6 | Confirmar pelo botão Sim, em seguida testar o caminho de voz em outra oferta | Uma confirmação inequívoca basta; reentrega não cria novo pedido; voz ambígua pede esclarecimento |
| 7 | Aceite ou recusa do profissional no ambiente de teste | Confirmação ao paciente somente na ordem efetivamente aprovada; sem mensagem para outro contato não autorizado |
| 8 | Concluir agendamento | PostgreSQL + Google Calendar consistentes e GET confirmado antes da mensagem de sucesso; texto/áudio concordam |
| 9 | Reentregar a mesma confirmação | Uma reserva, um evento e nenhuma segunda tentativa de envio |
| 10 | Pedir remarcação | Reserva original preservada até nova confirmação; nenhuma alteração em cascata |
| 11 | Confirmar novo horário | Alteração real verificada, ocupação antiga/nova consistente e resposta sem duplicação; respeitar limites implementados |
| 12 | Cancelar com confirmação | Estado da reserva e Agenda verificados antes do recibo; uma tentativa por operação |
| 13 | Testar áudio indisponível, HUMANO e PARAR | Fallback por texto, encaminhamento controlado e interrupção efetiva, sem inventar disponibilidade |
| 14 | Conferir briefing e encerramento | Resumo dos três campos; briefing 10 minutos antes quando o agendamento sobreviver; desligamento da janela e recibos sanitizados |

Biblioteca de aproximadamente 100–150 áudios e TTS para nomes/datas são requisitos da #212, não recursos concluídos. Não usar falas manuais do operador ou uma simulação neste chat como prova de automação no WhatsApp.

Somente clínica fictícia, agenda vinculada de testes e o WhatsApp pessoal do responsável neste primeiro ensaio. Nenhum paciente real, contratação, cobrança, ativação de serviço pago suspenso ou mensagem para familiares/profissionais está incluído por inferência. A ativação do ensaio não altera produção nem dispensa autenticação, consentimento ou revisão independente exigida pelo projeto.

Referências: #205, #212, PR #222 e PR #234; docs/evidence/neo-whatsapp-personal-inbound-20261114.json; docs/evidence/neo-write-probe-20261114.json.
