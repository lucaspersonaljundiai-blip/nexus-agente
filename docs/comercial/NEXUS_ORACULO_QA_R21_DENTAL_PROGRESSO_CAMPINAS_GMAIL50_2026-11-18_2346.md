# Projeto NEXUS — Oráculo | QA do canal R21 Dental Progresso Campinas e coorte Gmail #180
**Rodada:** 18/11/2026, ~23h46 BRT. **Estado:** qualificação documental; nenhuma abordagem realizada.
<!-- ORACULO-QA-R21-DENTAL-PROGRESSO-GMAIL50-20261118-2346 -->

## 1. Avanço efetivamente executado: R21 preexistente, canal WhatsApp corroborado
**R21 Dental Progresso (Campinas/SP)** já constava da [rodada 9, 27/10/2026](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/168#issuecomment-6454675357) como fornecedora/loja odontológica, **não como representante individual autônoma**. Naquela data, o botão de WhatsApp tinha caractere de espaço codificado e seu funcionamento não estava homologado; não se trata de novo lead.

**Fonte própria reaberta nesta rodada:** https://dentalprogresso.com.br/fale-conosco — rodapé explicita **“Chame no WhatsApp 19 99895-7579”**, e-mail público `vendas@dentalprogresso.com.br`, telefone `(19) 3737-4137`, endereço Av. Orosimbo Maia 337 (anexos 347 e 321), Campinas/SP. Rodapé atribui a loja a **Nova Dental Progresso Ltda., CNPJ 09.412.931/0001-71** (declaração da própria loja, não auditoria na Receita). O e-commerce informa que não vende no atacado *pelo site*; não inferir representação independente nem capacidade de indicar gestores.

**Validação material nova:** cliquei apenas o botão oficial de WhatsApp (sem enviar): o destino abriu `https://api.whatsapp.com/send?phone=5519998957579` com perfil público **“Dental Progresso Campinas 2”** e uma mensagem de ajuda comercial pré-preenchida. Assim o número e o destino do CTA foram conferidos diretamente em página pública; **a mensagem pré-preenchida NÃO foi enviada e não deve ser usada como se fôssemos clientes**. Isso resolve apenas a dúvida técnica antiga de destino do botão; não prova que a equipe aceite pesquisas, que haja decisor de parceria ou que recebemos resposta.

**Divergência identificada em segunda fonte primária:** a [SHOFU/contato, seção Área Clínica/SP](https://www.shofu.com.br/contato) lista **Dental Progresso/Sorocaba** com telefone `15 3326-4137` e WhatsApp `15 99729-0207`, mas na entrada **Dental Progresso/Campinas** indica telefone `19 3737-4137` e “WhatsApp `15 3326-4137`”. Este último coincide com o *telefone de Sorocaba* apresentado na mesma página e não coincide com o WhatsApp 19 do site próprio. **Não assumir que números são equivalentes ou que 15 3326-4137 é WhatsApp de Campinas; priorizar somente o canal 19 99895-7579 validado na fonte própria.** Tratar como inconsistência editorial/documental até esclarecimento, sem contato externo de teste.

**Resultado da qualificação:** R21 = reserva R já existente em Campinas, canal profissional WhatsApp corroborado, **HOLD D0** (interlocutor para pesquisa, autorização e linha comercial NEXUS ainda faltam). Nem fornecedor registrado equivale a 10 representantes individuais qualificados, nem o perfil da loja prova interesse.

## 2. Antiduplicidade e prioridades mantidas
Foram consultados os históricos completos das issues [#168](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/168) (**538 comentários anteriores**) e [#169](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/169) (**537 anteriores**) para confirmar **R21 já cadastrado**, sem criar novo ID/filial ou recontar WhatsApp. Sem alteração destrutiva à [matriz canônica](NEXUS_ORACULO_MATRIZ_30_CONTATOS_STATUS_2026-11-07.md): **10R + 10A + 10C = 30 oportunidades originais**, e nem todas estão plenamente qualificadas. **R07 Mazone** segue HOLD por evidência de atividade clínica em vez de fornecimento; **R09 Ética** segue HOLD por dados contraditórios e ausência de canal primário confiável. **R05 Dental Uniodonto** segue HOLD antirreplicação entre campanhas (cooperativa já abordada por e-mail complementar). **A07 VisionTax** segue HOLD por potencial sobreposição tecnológica. Fila interna de PREPARAÇÃO não alterada: **A01 Consultiva Contabilidade/Jundiaí → R10 Supradente/SP → C01 Odonto Consultoria/SP**. R21 não passa à frente da fila.

## 3. Gmail realmente consultado: campanhas separadas
Conta do conector conferida: **nexusia69@gmail.com**. A partir dos 40 IDs SENT explícitos na [issue #180](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/180) e dos outros 10 IDs originais reconciliados com histórico de SENT, **50/50 threads foram lidas novamente**, total **52 mensagens**, zero erros de leitura, zero truncamentos. **Somente resposta humana original constatada nesta coorte: Cantina Jundiaiense, NEGATIVA, 05/11/2026**, já registrada anteriormente: [conversa Gmail](https://mail.google.com/mail/u/?authuser=nexusia69%40gmail.com#all/1a18a6d6b3a832e7). Não é nova nem interessada.

**Bounces separados de pessoas e de outras campanhas:** Grupo Madero recebeu **DSN Failure** no próprio thread original (erro do servidor 550 5.7.1), [conversa](https://mail.google.com/mail/u/?authuser=nexusia69%40gmail.com#all/1a18a5ffb38a135b). Agência Eccho já consta historicamente como bounce de uma **thread DSN separada**, não resposta humana. Ommed é bounce de **campanha complementar**, fora dos 50. Notificações de campanhas de clínicas igualmente não são retornos de patrocinadores. `SENT` comprova envio pelo Gmail, **não entrega, leitura ou resposta**.

**Triagem nova adicional:** busca `in:anywhere after:2026/11/17 -in:sent -in:drafts` retornou **44 mensagens recebidas (incluindo spam, sem paginação restante)**, predominantemente avisos automáticos de oportunidades 99Freelas e alertas de segurança/serviços. Nenhuma nova resposta humana sobre NEXUS, patrocinadores da #180 ou parceiros comerciais apareceu nesse recorte. A negativa histórica de 05/11 não foi recontada. Não escrever comentário repetitivo de “zero” na issue #180, nem notificar o fundador apenas por ausência de respostas.

## 4. Material para Úrsula — preparação INTERNA, NÃO ENVIAR
**WhatsApp condicional, específico R21 (usar somente com autorização nominal e linha NEXUS habilitada):**

> Olá, equipe Dental Progresso de Campinas! Sou Úrsula, do Projeto NEXUS, de Jundiaí. Vi o contato profissional de vocês no site da loja. Estamos ouvindo fornecedores que lidam com consultórios odontológicos sobre desafios gerais de agenda e recepção. Há alguém que converse com responsáveis por clínicas e possa responder duas perguntas rápidas, sem dados de clientes ou pacientes? Se o tema não for pertinente, agradeço e não insistiremos.

**Duas perguntas se houver aceite:**
1. “Vocês lidam diretamente com donos/gestores de clínicas, ou o contato é principalmente comercial de materiais?”
2. “De forma geral e sem identificar empresas ou pacientes, que dificuldades de agendamento, faltas ou remarcações vocês observam nesse mercado?”

**Ligação futura, até 30 segundos, somente se as condições forem cumpridas:**
> Bom dia! Sou Úrsula, do Projeto NEXUS. Enviamos um WhatsApp em [DATA REAL COMPROVADA] sobre duas perguntas voluntárias para profissionais do setor odontológico. Há alguém responsável com quem possamos falar, ou preferem que não retornemos? Obrigada.

**Respostas breves a objeções:** “Sem tempo” → “Compreendo; encerramos por aqui.” “Vendemos materiais, não prestamos consultoria” → “Obrigado por esclarecer. Só buscamos opiniões gerais de quem conhece clínicas; se não for tema da equipe, não insistiremos.” “Como obtiveram contato?” → “No site oficial da própria Dental Progresso, página Fale Conosco.” “Enviar por escrito” → “Posso deixar as duas perguntas pelo mesmo canal somente se for conveniente para vocês.” Não pedir listas de clientes/pacientes; não alegar tecnologia validada, parceria existente, comissão ou retorno financeiro.

**Protocolo obrigatorio:** não usar telefone de testes Meta; primeiro WhatsApp por linha profissional própria do NEXUS, com **autorização nominal** e registro de envio/hora reais; **aguardar dois dias úteis completos** sem resposta ou recusa, excluindo o feriado nacional **20/11/2026**; ligação humana comercial somente depois e com **autorização telefônica separada**. Como **não existe D0 enviado**, o prazo de dois dias úteis não começou. Não promover R21 para contato ativo nesta rodada.

## 5. Executado vs plano
**Executado aqui:** pesquisa em páginas oficiais R21/SHOFU, clique não transacional no CTA, reconciliação nos comentários e matriz, leitura das 50 threads Gmail e triagem recente, material escrito para Úrsula, registro versionado. **Não executado:** mensagem/e-mail externo, ligação, aceitação de termos, pagamento, entrevista, treinamento humano de Úrsula, contato com R21, atualização de base 30 ou atividade independente de outros agentes.

**Próximos passos, apenas planejamento:** manter A01→R10→C01 como fila documental; qualificar interlocutores responsáveis; resolver divergências R07/R09 e linha/autorização antes de qualquer D0; monitorar exclusivamente respostas humanas novas das coortes corretas, registrando bounces fora da contagem de interessados.
