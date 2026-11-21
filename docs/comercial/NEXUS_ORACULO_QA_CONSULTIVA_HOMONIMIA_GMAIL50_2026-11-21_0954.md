# Oráculo — QA de rota comercial A01/A03 e Gmail #180 — 21/11/2026, 09h54 BRT

Execução exclusivamente documental, sem mensagens, ligações, gastos, compromissos ou repasse de dados a terceiros. Issues de controle: [#168](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/168), [#169](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/169), [#180](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/180).

## 1. Achado verificável — risco de homônimos na prioridade A01

- [APCD, benefício **Consultiva Contabilidade**](https://www.apcd.org.br/beneficios/consultiva-contabilidade) identifica atendimento da Consultiva especializada no segmento odontológico em **Jundiaí e São Paulo**, e informa **WhatsApp (11) 93905-2840**, unidade de Jundiaí (11) 2923-7850. É a referência da ficha **A01**, não demonstra parceria com NEXUS.
- [consultiva.com.br](https://consultiva.com.br/contato/) usa o mesmo nome genérico, mas apresenta endereço **Porto Alegre/RS**, WhatsApp **(51) 3376-1420** e e-mail comercial@consultiva.com.br. **Não há prova de identidade jurídica com o estabelecimento da APCD.** O domínio e canal do RS **NÃO** devem ser associados à ficha A01 nem acionados em seu nome. Não afirmar que são empresas juridicamente distintas sem comprovação CNPJ.
- Controle executado: foi inserido alerta de homonímia **na mesma linha A01**, sem criar ficha ou alterar ordem de prioridade. A01 continua em triagem, não liberada para WhatsApp sem linha comercial NEXUS e autorização nominal.

## 2. A03 Insight Contábil — consolidação de responsável público Jundiaí

O [site institucional](https://insightcontabil.com.br/) confirma atendimento em Jundiaí, segmento **dentistas** listado, WhatsApp institucional **(11) 93211-0102**, contato@insightcontabil.com.br e **Lucas Mendes** como contador e responsável técnico (CRC-SP 1SP334753/O-3 *declarado pela empresa*, sem checagem independente no conselho). Esses dados já tinham aparecido no histórico das issues; **não se trata de pessoa ou lead novos**. Integração da identificação à ficha canônica A03 evita perder o contexto. Lucas Mendes **não** foi confirmado como decisor da colaboração nem titular do WhatsApp.

## 3. Auditoria de Gmail — coortes rigorosamente separadas

- Conta conectada verificada: **nexusia69@gmail.com**.
- Coorte de patrocinadores da **#180**: busca em SENT de **28 a 30/10/2026** recuperou **53 envios**. Excluídas **RD Saúde (envio separado), FGM e Sicoob**, foram **50 envios históricos originais**. Leitura via Gmail das **50/50 conversas**, **52 mensagens**, **0 erros**, **0 truncamentos**.
- **Não há resposta humana NOVA** nesses 50 fios. Única resposta humana identificada continua a **negativa de 05/11 da Cantina Jundiaiense** ([conversa](https://mail.google.com/mail/u/?authuser=nexusia69%40gmail.com#all/1a18a6d6b3a832e7)), sem recontato. **Madero** tem devolução técnica no fio original ([conversa](https://mail.google.com/mail/u/?authuser=nexusia69%40gmail.com#all/1a18a5ffb38a135b)); **Eccho** tem devolução técnica histórica em fio DSN separado. Nenhuma das duas conta como interessado.
- **16 envios complementares** de abordagem NEXUS/patrocínio realizados de 04 a 20/11, não pertencentes aos 50: **16/16 fios lidos**, sem nova resposta humana; **Ommed** contém bounce 550 5.1.1 e fica marcado como **campanha complementar**. O cabeçalho/assinatura de uma mensagem não prova trabalho independente de agentes.
- Busca incremental **in:anywhere, a partir de 20/11, excluindo SENT/rascunhos**: **11 recebimentos**, todos avisos automáticos 99Freelas; nenhum retorno humano comercial. Inclui pesquisa em todas as pastas, inclusive Spam. Clínicas, mensagens enviadas, avisos automáticos e DSNs não foram contados como patrocinadores interessados.
- **50 SENT não são 50 entregas.** Não houve e-mail novo, reenvio por silêncio, resposta, aceite ou alteração da #180 nesta verificação.

## 4. Cartão para Úrsula — APENAS RASCUNHOS

**Prioridade existente para preparo:** A01 Consultiva/APCD Jundiaí → R10 Supradente/SP → C01 Odonto Consultoria/SP. A03 Insight continua alternativa local contábil; nenhum D0 iniciou.

**WhatsApp individual A01, após autorização nominal e linha oficial:**
> Olá, equipe Consultiva Contabilidade, vinculada ao benefício da APCD! Sou Úrsula, do Projeto NEXUS, criado por Lucas Felipe Sanguino. Estamos ouvindo profissionais que acompanham consultórios odontológicos sobre organização da recepção, faltas e remarcações. Quem seria a pessoa indicada para responder duas perguntas rápidas, sem dados de pacientes, sem compromisso e sem proposta comercial agora?

**WhatsApp alternativa A03, após autorização nominal e linha oficial:**
> Olá, equipe Insight Contábil! Sou Úrsula, do Projeto NEXUS, criado por Lucas Felipe Sanguino. Vi no site de vocês que atendem dentistas em Jundiaí. Estamos fazendo duas perguntas sobre dificuldades gerais de agenda e atendimento em clínicas. Quem da equipe seria a pessoa adequada para conversar alguns minutos, sem compartilhamento de dados de clientes?

**Ligação condicional de abertura (até 30 s):**
> Bom dia, meu nome é Úrsula, do Projeto NEXUS. Enviamos uma mensagem há dois dias úteis ao canal profissional de vocês sobre uma pesquisa curta com quem conhece a rotina de clínicas odontológicas. Seria possível falar com a pessoa mais indicada? Não é uma venda nem precisamos de dados de pacientes.

**Perguntas de pesquisa:** (1) Quais dificuldades de agendamento e faltas costumam surgir nas clínicas com que vocês trabalham? (2) Quem da equipe pode avaliar se faria sentido conversar novamente sobre esse problema, sem compromisso?

**Objeções:** ocupado → “Compreendo; podemos encerrar por aqui.”; não interessado → “Obrigado. Respeitaremos sua preferência e não insistiremos.”; perguntar origem do contato → “Foi divulgado publicamente pela APCD / site institucional, sem uso de contatos de pacientes.”; solicitar proposta → “Esta etapa é apenas pesquisa; qualquer proposta precisará ser avaliada pelo fundador, sem promessa de preços, comissões ou benefícios.”

**Portões:** validar destinatário/organização e número → autorização individual + linha comercial NEXUS → registrar D0 **somente após envio real comprovado** (ID, canal, horário, texto, operador e autorização) → dois dias úteis **completos** e sem resposta/recusa → autorização telefônica **separada** → uma ligação em horário comercial. 20/11 foi feriado nacional e 21–22/11 são fim de semana; não usar calendário corrido como dia útil. **Nada autorizado/enviado nesta execução.**

## 5. Saldo e próximos passos

**Executado:** rechecagem de duas fontes primárias para homônimo; reconciliação segura de A01 na matriz existente; identificação nominal institucional A03 no cadastro sem promover responsável a decisor; auditoria 50 fios #180 + 16 suplementares; material condicional para Úrsula.

**Não executado:** revalidação atual dos 30 contatos completos (históricos: **10 R/fornecedores, 10 A, 10 C**, sem equivaler a 30 parceiros comprovados). **Bloqueios:** linha comercial NEXUS, autorização individual D0, identificação do interlocutor de parcerias, alguns canais de WhatsApp e conflito de escopos concorrenciais. Nenhum agente independente teve execução comprovada nesta rodada.
