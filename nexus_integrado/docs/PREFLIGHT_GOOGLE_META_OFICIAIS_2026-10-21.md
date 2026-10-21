# NEXUS — Etapa prática da integração oficial Google Agenda + WhatsApp

Registro: 21/10/2026. PR consolidado #25, branch `release/nexus-offline-pilot-candidate-20261021`.

## O que foi verificado externamente nesta rodada

A conexão Google Calendar **do ChatGPT** listou um calendário secundário de proprietário chamado **NEXUS — TESTES**. A consulta **somente de disponibilidade** no intervalo 22/10/2026 00:00 a 29/10/2026 00:00, fuso America/Sao_Paulo, concluiu sem erro do provedor e sem janelas *busy*. **Nenhum compromisso foi criado, modificado ou removido.** Não inscrever essa informação como “horários livres”: ausência de eventos não cria turnos, regras de serviço, profissionais ou agendamentos.

**Limitação crítica:** o conector Google do ChatGPT não concede um token OAuth ao backend do NEXUS. O teste acima comprova somente que há uma agenda de testes consultável pelo conector do ChatGPT, não que o NEXUS esteja conectado ao Google.

## 1 — Leitor Google oficialmente compatível, por clínica, apenas eventos

Novo módulo `nexus_adaptacao/google_clinic_reader.py`:

- `ClinicGoogleReadGrant`: objeto transitório de credencial injetada por um cofre/autorizador confiável do backend, associado à clínica, lista explícita de calendários autorizados, escopo, vencimento, permissão e estado de pausa.
- `read_scoped_google_busy`: chama **o leitor GET existente** `fetch_google_busy_snapshot`, nunca implementa outro transporte. Exige agenda autorizada, escopo `https://www.googleapis.com/auth/calendar.events.readonly` **sem escopos de escrita**, token ainda válido, consentimento e identidade atestados pelo backend, e período futuro limitado.
- Resulta em `GoogleBusySnapshot` com bloqueios anônimos. Sem nome de paciente, histórico clínico, resposta de WhatsApp, criação de evento ou confirmação de reserva.
- Nenhuma credencial é buscada via ChatGPT ou criada automaticamente. A aprovação `clinic_consented_upstream` é uma **atestação do chamador**, não prova de autenticação nem de LGPD; não publicar o módulo diretamente com flags controladas por HTTP.

**Para efetuar o primeiro GET real pelo próprio NEXUS**, ainda será necessária autorização OAuth separada e guardada no ambiente privado do titular do calendário de testes. O repositório já dispõe de procedimento local histórico de OAuth somente leitura em `nexus_google_v09.py`, mas a autenticação desktop não significa OAuth multi-clínica pronta. Não colocar `credentials.json`, tokens ou refresh tokens no repositório, anexos ou chat.

## 2 — Preparação oficial do webhook Meta (GET)

Novo módulo `nexus_adaptacao/meta_webhook_handshake.py` implementa, sem HTTP público, a verificação do callback `hub.mode=subscribe`, `hub.verify_token` e `hub.challenge`.

- Exige token configurado **fora da requisição**, de um segredo privado.
- Compara token em tempo constante e devolve apenas o desafio numérico em texto puro quando autenticado.
- Rejeita parâmetros repetidos, parâmetros extras, modos incorretos, consulta malformada e tokens incorretos sem expor o segredo.
- Nenhuma mensagem WhatsApp é enviada e nenhuma inscrição Meta é concluída pelo módulo isoladamente.

A verificação posterior de POST `X-Hub-Signature-256` já existe em `integration_envelope.py` e `provider_receipts.py`, exclusivamente como contrato de testes/recebimento validado. **Ainda não há endpoint HTTPS público configurado, conta WhatsApp Business conectada, assinatura de webhook ativa ou envio Meta autorizado.**

## 3 — Próximas dependências reais, sem alegação de conclusão

Google:
1. Autorizar a **aplicação NEXUS** em um projeto Google Cloud de testes, com consentimento explícito do titular, tela OAuth, URI de retorno e escopo mínimo.
2. Guardar segredos e refresh tokens em cofre de credenciais separado por clínica; comprovar revogação e verificar calendário secundário permitido, nunca agenda pessoal.
3. Integrar runtime do servidor com o grant, provar GET real, detectar ocupação e tratar 401/403/429, paginação/limite e fuso.
4. Somente depois implementar escrita de eventos via autorização distinta, com controle de concorrência/idempotência, confirmação dupla, rollback/saga e auditoria.

Meta:
1. Configurar app e conta WhatsApp Business oficial de testes no Meta Developers, vincular número e Webhook HTTPS de testes, configurar token de verificação em segredo privado, fazer handshake GET real.
2. Associar número Meta a cada clínica e verificar assinatura POST nos bytes brutos antes de analisar o corpo; preservar IDs anônimos e o status de entrega.
3. Implementar autorização de envio, templates e regras atuais de mensagens, custos internos e limites, consentimento, supressão, pausa de emergência e deduplicação antes de qualquer mensagem para paciente real.
4. Validar dois cliques de seleção/confirmar, expiração, agenda atual e conflitos, com contas de teste e aprovação humana.

## 4 — Cinco frentes

- **Segurança:** segredo OAuth/Meta nunca entra no GitHub; escopo de leitura e bloqueio por clínica/revogação.
- **Agenda:** GET de eventos retorna bloqueios; **ausência de busy não cria disponibilidade**. Confirmação e escrita continuam separadas.
- **Integrações:** contrato de leitura por clínica e assinatura GET Meta preparados, com 100% dos testes por transportes fictícios; apenas ChatGPT verificou acesso externo à agenda de teste.
- **Custos:** nenhuma operação nesta rodada conta ou cobra paciente. Preço ao cliente por clínica + pacientes únicos atendidos; despesas Meta/IA seguem internas.
- **Captação:** demonstração segura com dados fictícios, sem mensagens automáticas a empresas, sem prometer resultados operacionais já medidos.

Nenhuma alteração à `main`, ao serviço Render público, ao projeto NÁUTILOS, ao conteúdo de calendários, a números WhatsApp nem a bancos de clínicas reais. Ainda NÃO aprovar o piloto em produção sem evidência dos nove gates externos de `pilot_readiness.py`.
