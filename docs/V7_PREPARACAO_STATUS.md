# V7 — preparação e evidências (17/11/2026)

Lucas confirmou o uso das versões corrigidas dos áudios na conversa de voz.
Não falta nova confirmação editorial. Isso não comprova implantação nem reteste.

## Concluído no código

- Apresentação antes das perguntas e da oferta; uma pergunta por vez.
- Botões HMAC vinculados ao run, destinatário e revisão da pergunta. Texto numérico também é aceito quando responde à mensagem exata.
- Estado, resposta e próxima saída gravados na mesma transação PostgreSQL. Respostas rápidas aguardam o resultado do áudio correspondente.
- Inbox com replay autenticado; outbox de tentativa única. Timeout, crash ou commit incerto bloqueiam reenvio automático.
- Receptor WSGI confirma à Meta somente após commit; botões do agendamento só chegam ao receptor V6 após completar o questionário.
- Composição privada adia a disponibilidade e o início do TTL até terminar as perguntas. Mantém os dois cliques e o executor de booking/readback da V6.
- Resumo da consulta inclui o briefing persistido antes da confirmação. Áudios de oferta/resumo/recibo/encerramento têm fases próprias e dependem do texto correspondente.

## Áudios

Os 30 MP3 originais foram recuperados do arquivo pinado e transcritos automaticamente com faster-whisper small, revisão do modelo `536b0662742c02347bc0e980a01041f333bce120`. Os hashes de cada MP3 foram conferidos. Não houve escuta humana.

Evidência completa: [transcrições](V7_AUDIO_TRANSCRIPTS.json).

Foram preparados 11 arquivos a partir da voz original: 10 etapas do caminho solo e uma correção de remarcação, que permanece fora desse reteste. Os cortes removem convites a entrada por voz não suportada, separam presença/tipo de exame e removem promessas incompatíveis. A pergunta condicional usa o trecho “me diga qual”, com as opções de exame no texto/botões.

A transcrição do áudio 12 indica um trecho adicional de orientação interna sobre confirmação no banco/agenda. A versão editada o remove; o original não deve ser enviado como correção. No áudio 30, a frase inicial difere do roteiro escrito. A grafia de nomes próprios na transcrição automática não é prova da pronúncia.

Os arquivos editados foram transcritos novamente e comparados semanticamente com suas etapas. Proveniência, intervalos de corte, hashes e transcrições estão no [manifesto editado](V7_AUDIO_EDITED_RELEASE.json). O carregador aceita apenas o hash exato desse manifesto e dos arquivos correspondentes. Isso não autoriza envio sem run/consentimento/registro de upload válidos.

## Validação comprovada

Commit `0fd1f0b197165960318b4ef3da8e2bac11293a15`:

- [V7 + PostgreSQL 16 e regressões do runtime/host V6](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/44143557101): 42 testes V7, 16 de runtime V6 e 15 de host V6 passaram.
- [Recibos V6 + PostgreSQL 18](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/44143557084): passou.
- [Verificações unitárias independentes V6](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/44143557107): passou.

São testes com provedores simulados e bancos descartáveis; não comprovam entrega no WhatsApp nem criação de evento V7. Dois testes adicionais de integridade dos arquivos editados passaram localmente e foram acrescentados para a próxima rodada.

## Pendente para operação

1. Migração aditiva aplicada e conferida no PostgreSQL privado em 17/11, aproximadamente 15h15 (Brasília). Quatro tabelas presentes: conversations, inbox, outbox e media_assets; permissões mínimas do runtime conferidas.
2. Preparar uploads pinados e recibos no registro `nexus_v7_test.media_assets` com o administrador privado. O runtime tem apenas SELECT nesse registro; comando privado de upload agora disponível em scripts/v7_private_media_upload.py; exige aprovação explícita e serviço privado exato. Provisionamento do run continua pendente.
3. Compor e configurar o executor privado V7, o novo run e a montagem do webhook no Render. Não iniciar o driver antigo V6, que continua começando pela oferta.
4. Conferir credenciais, consentimento, destinatário e um novo horário realmente livre. Preservar o evento V6 de 18/11/2026, 10h–10h30.
5. Reteste ponta a ponta, avaliação da experiência por Lucas e encerramento dos acessos temporários. O encerramento deve também verificar tentativas incertas do outbox V7; não reutilizar o teardown V6 sem essa verificação.

Após autorização específica de Lucas, o commit c077a99b24f4ebe209f46793ab1ff7ca5ad421ff foi implantado no terminal temporário existente. Render confirmou LIVE no deploy dep-dbu9i061egvs73ftf7f0 às 15h12 de 17/11/2026. A migração foi aplicada via Shell, com conexão privada validando banco/usuário; nenhuma credencial foi exposta. O serviço público e o evento V6 foram preservados.

Conferência posterior: zero mídias READY e zero conversas V7. O terminal tem credencial Meta presente, porém não tem configuração de novo piloto nem flag de ativação. Nenhum upload Meta, mensagem WhatsApp ou evento V7 ocorreu até essa conferência. A preparação continua draft. O comando de upload grava a tentativa antes do I/O e bloqueia repetição em caso de timeout/crash; não envia mensagens.
