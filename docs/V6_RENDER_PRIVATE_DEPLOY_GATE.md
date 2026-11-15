# NEXUS V6 — implantação privada com bloqueios reais (15/11/2026)

**Estado: NÃO IMPLANTADO. NÃO AUTORIZAR WHATSAPP REAL.** Este documento descreve somente o caminho seguro para reaproveitar a infraestrutura existente. Não é um resultado de teste operacional.

## Inventário confirmado somente por metadados (Render)

- Serviço de teste `nexus-agenda-login-teste` (`srv-dbqgsqgn74is73c5hn40`): deploy *live* de `8e8b89e3c5e6bb458c7f746c6ab46a724fd8eacb` em 15/11/2026, branch `work/integrated-runtime-acl-audit-20261114`, auto-deploy desligado; **não roda a V6 da PR #284**.
- Serviço `nexus-whatsapp-entrada-teste` (`srv-dbqgbnmi0phs73cjgfp0`): mesmo commit *live*; nenhuma troca de branch/deploy feita por esta trilha.
- PostgreSQL existente de teste `nexus-whatsapp-inbox-teste-2xft` (`dpg-dbqggalbedkc73dhkn30-a`): disponível, IP allowlist vazia (manter assim). O conector externo de consulta SQL foi recusado por esse bloqueio; **não equivale a erro de credenciais ou esquema**.
- Outro PostgreSQL `nexus-whatsapp-test-inbox` (`dpg-dbcp0h7avr4c73ctspb0-a`): não usar por inferência. Não houve criação de banco/serviço adicional nem mudança de rede.

## Evidência já existente no GitHub (separada de produção)

- PR #283 conserva a trilha de custódia/reconciliação V5, não mesclar nem eliminar.
- PR #284 (draft) implementa o núcleo V6 separado com `nexus_v6_test`, reserva atômica, controle de expiração, escolha WhatsApp assinada e ponte Google Calendar.
- GitHub Actions usa PostgreSQL real, porém **descartável**, sem acesso à rede do Render. Calendar/Meta externos são simulados nesses testes. Sucesso CI demonstra comportamento do código, não Google OAuth nem WhatsApp reais.
- A reserva `WRITE_ATTEMPTED` impede segunda criação em timeout. A nova `provider_lease` é commitada em PostgreSQL **antes** de qualquer chamada remota; fechamento de execução é bloqueado enquanto há lease ACTIVE. Fechamento de reserva CONFIRMED não apaga comprovantes. Uma escrita sem recibo confirmado fica HOLD.

## Sequência de ativação, SEM criar custo novo

1. **Revisão independente do código e dos gates** (especialmente PR #284 e vínculo de lease/prewrite), com aprovação separada da V5.
2. **Seleção explícita de serviço Render de teste já existente**; confirmar branch, commit, variáveis e rollback. Não trocar branch de serviços em uso nem ligar auto-deploy por tentativa.
3. **Acesso ao PostgreSQL somente de dentro do serviço privado autorizado**, usando papel de privilégio mínimo. Inspecionar `nexus_v6_test`, permissões e objetos existentes; aplicar migração revisada somente nesse namespace, se não existir. Nada de abrir IP allowlist nem executar `TRUNCATE` ou fixtures no Render.
4. **Consentimento OAuth de operador autenticado, escopo READ/WRITE correto** e calendário exclusivo de teste, sem usar `primary`. Comprovar `events.list`, criar um evento fictício e fazer readback pelo ID determinístico; registrar evidência sanitizada. O código sozinho não cria autorização.
5. **Entrada Meta isolada**: testar assinatura HMAC, telefone de teste, remetente exclusivo, replay e persistência antes do ACK; fazer duas escolhas explícitas (horário e confirmação) antes de qualquer CREATE. Conferir imagem, áudios, botões, hora America/Sao_Paulo e recibos de entrega.
6. **Rodar o teste E2E apenas com o destinatário autorizado**. Guardar hash de execução, evento e resposta, sem números/tokens/dados clínicos em log. Testar duplicidade, revogação, expiração e reconciliação.
7. **Somente após prova real de ponta a ponta e revisão**: manter a V6 no serviço de teste escolhido; não promover para clínicas/produção automaticamente.

## Bloqueios atuais

- Não foi provada a existência/permissão do schema V6 no PostgreSQL persistente (consulta externa bloqueada de propósito).
- Não há deploy Render da V6 da PR #284.
- Não há evidência de OAuth READ/WRITE real, CREATE/GET de Google Calendar de teste e recibo Meta/WhatsApp V6 sob a nova execução.
- Antes de qualquer operação real, falta vincular o prewrite check autorizado e o fluxo de duas confirmações a uma operação/lease privada; testar a integração completa e revisar as mudanças.

**Não confundir:** CI verde não é agendamento real. Nenhum bloqueio autoriza contornar autenticação, abrir rede ou alterar produção.
