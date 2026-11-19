# NEXUS Oráculo — procedimento reproduzível de conferência de coortes e antidupe
**Registro de verificação:** 19/11/2026, ~05h55 BRT. **Objetivo:** preservar as 30 fichas R/A/C e conferir retornos reais das campanhas sem disparar mensagens. Documento de procedimento, **não lista de contatos novos** e **não evidência de parceiro interessado**.

## Coorte imutável de 50 patrocinadores — issue #180
Fonte da delimitação: [issue #180](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/180), [issue matriz comercial #168](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/168), [issue roteiro #169](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/169).

1. Confirmar perfil Gmail conectado `nexusia69@gmail.com`.
2. Localizar mensagens `in:sent after:2026/10/27 before:2026/10/31`. Nesta execução o conector recuperou **53** registros SENT do lote relevante, mas três **não pertencem aos 50 da #180**:
   - `1a1830fc252a9b08` — FGM `comunicacao@fgmdentalgroup.com`, campanha/encaminhamento específico;
   - `1a181c462c4da8a5` — Sicoob `marketing@sicoob.com.br`, campanha específica;
   - `1a18e9c449124c68` — RD Saúde `projetossociais@rd.com.br`, contato complementar.
   **53 − 3 = 50 threads originais.** IDs e destinatários devem ser usados como chave de coorte para evitar incluir mensagens complementares, respostas históricas como envios adicionais ou campanhas de clínicas. A issue #180 enumera parte dos IDs; reconciliar com SENT e #67 antes de supor que os 40 IDs diretamente visíveis na issue representem os 50.
3. Ler as **50 conversas**, não apenas os 50 e-mails enviados; esta rodada retornou **50/50 threads, 52 mensagens, zero erro e zero truncamento**. No conteúdo adicional:
   - **Cantina Jundiaiense:** [resposta humana NEGATIVA, 05/11/2026](https://mail.google.com/mail/u/?authuser=nexusia69%40gmail.com#all/1a18a6d6b3a832e7). **Histórica**, sem novo contato;
   - **Madero:** [devolução técnica](https://mail.google.com/mail/u/?authuser=nexusia69%40gmail.com#all/1a18a5ffb38a135b), **não manifestação de interesse**.
   - **Agência Eccho:** [devolução em thread de notificação separada](https://mail.google.com/mail/u/?authuser=nexusia69%40gmail.com#all/1a18a71147017c21); pertence à coorte original, não deve ser perdida por estar fora da thread inicial. **Ommed** [bounce complementar](https://mail.google.com/mail/u/?authuser=nexusia69%40gmail.com#all/1a1de75d44d2d8ba) **não pertence aos 50**.
4. Complementar com busca de **recebidos novos, inclusive spam**, jamais classificando `SENT`, alertas automáticos, códigos de login, newsletters, bounces ou respostas de campanha de clínicas como patrocínio humano. Em 19/11, `in:anywhere after:2026/11/18 -in:sent -in:trash -in:drafts` retornou 14 resultados, sem próxima página, de Mozilla, Google e 99Freelas — **zero resposta humana nova pertinente nesse recorte**. Isto não comprova ausência de respostas para sempre nem dispensa reabrir a coorte em execução posterior.
5. Se surgir mensagem humana, identificar *empresa + categoria de campanha + data + classificação* (**positiva, informações, negativa, ambígua**) + URL exata da conversa e resposta sugerida. Não aceitar condições nem enviar proposta vinculante sem aprovação aplicável. Se houver só zero, **não criar comentário repetitivo na #180 nem notificar o usuário apenas pelo zero**.

## Registro canônico — 30 fichas (10 R + 10 A + 10 C)
Referência: [matriz](NEXUS_ORACULO_MATRIZ_30_CONTATOS_STATUS_2026-11-07.md) e [gate de prontidão](NEXUS_ORACULO_GATE_30_A09_TR_GMAIL50_2026-11-19_0147.md). Mantêm-se 18 HOLD documentais; 10 com WA documental e sem HOLD explícito, mas **zero contatos liberados**. Não somar subcontatos de uma mesma empresa, franquias/aliases, outras unidades ou reservas já documentadas aos 30 canônicos.

**Triagem de fontes públicas nesta execução:** buscas por representantes de fabricantes, equipes comerciais e contabilidades/consultorias em Jundiaí, Campinas e São Paulo retornaram perfis já registrados ou não elegíveis. Exemplos de antidupe: **Apoio Dental R41** (vendedores da equipe já documentados), **6B Invent R26** (dois telefones atacadistas já constantes do R13), **CF Contabilidade Jundiaí** (reserva já registrada), **A32 FS CONT**, **R01 Pronew**, **C11 DO! Consultoria** e **Gestão Evolua**. Não criar novas empresas sem comparar primeiro textos **integrais dos comentários** #168/#169, além dos arquivos e da matriz. Diretórios com números de exemplo ou nicho ambíguo permanecem em HOLD; para fonte oficial FAVA em SP, observar o [alerta anterior](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/168#issuecomment-6963576958).

## Cartão de uso interno para Úrsula — sem contato executado
A [carteira 3×3 já preparada](NEXUS_ORACULO_CARTEIRA_3X3_RESERVAS_GMAIL50_2026-11-19_0253.md) contém nove mensagens WA personalizadas, duas perguntas de qualificação, objeções e ligação breve. Primeira fila **A01 Consultiva → R10 Supradente → C01 Odonto Consultoria** é somente para pesquisa e **não autorização**.

**Regra:** linha comercial NEXUS adequada + autorização individual → mensagem WA de fato enviada e registrada (D0) → dois dias úteis *completos* sem resposta/recusa (excluir fins de semana e feriado nacional de **20/11/2026**) → autorização telefônica separada → no máximo uma ligação em horário comercial. **D0 de todos não iniciado**. Respeitar opt-out, evitar dados de pacientes e promessas de comissões, integração ou ganhos não verificados.

## Execução vs. plano
**Executado e verificado:** leitura de #168/#169/#180; varredura textual antidupe dos 544 e 543 comentários (respectivamente); pesquisa de fontes públicas; Gmail 50/50 threads + recentes; criação deste **protocolo de auditoria**. **Não executado:** WhatsApp, e-mails externos, telefonemas, gastos, aceite de proposta, substituição de R07/R09 ou treinamento presencial. Nenhum trabalho por agente separado foi comprovado. **Próximos passos planejados:** qualificar pessoas competentes e canais sem concorrência, aguardar novos retornos humanos e solicitar aprovações antes de qualquer D0.
