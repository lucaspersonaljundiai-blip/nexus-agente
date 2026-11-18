# Oráculo — requalificação A07 VisionTax + auditoria Gmail #180
**Data:** 18/11/2026, rodada ~18h50 BRT. **Situação:** pesquisa documental concluída; nenhuma abordagem realizada.

## 1. Identidade da ficha existente e antidupe
- **A07 Vision Tax / VisionTax** — **ID canônico já cadastrado em #168** (rodada original de 27/10/2026); NÃO criar A11, reserva, novo parceiro ou segundo registro.
- Os históricos de 31/10 (#168, comentário `6539766597`) marcavam A07 em HOLD por divergência de telefones, falta de prova primária de nicho e local. Em 01/11 (#168, comentário `6564421395`) houve descoberta de **risco concorrencial** via Gerencie Odonto da Vision Tax; HOLD já vigente. Em 28/10 (#168, comentário `6482756753`) o domínio dava falha PHP, então não havia confirmação do conteúdo do site.
- **Mudança documental efetiva agora:** o site institucional `https://visiontax.com.br/index.html` responde e publica explicitamente serviços contábeis para **dentistas/clínicas**, e contato com número e link clicável de WhatsApp. Isto corrige a ausência de fonte primária de especialização/canal do histórico; **não remove HOLD concorrencial**.

## 2. Fontes atualizadas (18/11/2026)
1. **Fonte primária** https://visiontax.com.br/index.html : título “A contabilidade que a sua clínica precisa”; foco em dentistas; **contato@visiontax.com.br**; **telefone (11) 95395-6778**. Links “SAIBA MAIS”, “QUERO SER PARCEIRO” e “Fale com os especialistas” apontam para `wa.me/5511953956778?text=Gostaria+de+saber+mais` (destino público inspecionado sem enviar). WhatsApp **institucional**, não número pessoal de decisor.
2. **Cadastro econômico secundário** https://casadosdados.com.br/solucao/cnpj/vision-tax-assessoria-contabil-ltda-37589325000161 : razão social Vision Tax Assessoria Contábil Ltda, CNPJ 37.589.325/0001-61, atividade contábil, sede cadastrada **Rua Serra de Botucatu, 878, sala 604, São Paulo/SP**. Nele consta telefone distinto `(11) 5395-6778` e e-mail `vision.tax@outlook.com`. **Não presumir** equivalência do telefone cadastral com o WhatsApp do site, nem que cadastro prove endereço operacional atual.
3. **Divergência geográfica:** página própria exibe **Av. Italo Adami, 255, Vila Zeferina** (Itaquaquecetuba/SP segundo geografia do logradouro; site omite cidade), enquanto cadastro empresarial traz São Paulo capital. https://www.solutudo.com.br/empresas/sp/itaquaquecetuba/contabilidade/vision-tax-assessoria-contabil-23037182 apresenta outro número e endereço em Itaquaquecetuba. **Endereço operacional / unidade atual não resolvidos**.
4. **Risco de sobreposição tecnológica já identificado:** https://gerencieodonto.com.br/ (produto atribuído à Vision Tax conforme #168, 01/11, comentário 6564421395) anuncia agenda, confirmações WhatsApp e sincronização Google Calendar; não divulgar arquitetura NEXUS e não tratar como parceiro prioritário sem avaliação.
5. O CTA “**QUERO SER PARCEIRO DA VISIONTAX**” leva ao mesmo WhatsApp do atendimento e aparece no fluxo comercial de **assinar contrato como cliente**; **não comprova programa de indicação recíproca ou canal institucional de parcerias B2B**. O número “mais de 300 clínicas” é declaração publicitária do site, não verificação independente.

### Decisão
**A07: FONTE PRIMÁRIA RECUPERADA / WHATSAPP INSTITUCIONAL DOCUMENTADO / HOLD ESTRATÉGICO mantido** (concorrência funcional, decisor desconhecido, endereço divergente, linha de saída e autorização ausentes). Sem contato externo.

## 3. QA do conjunto 10 R + 10 A + 10 C
- Verificadas as issues #168 e #169, com **533 e 532 comentários preexistentes**, respectivamente, e a matriz histórica de 30 na #168. **Não houve alteração dos 30 IDs canônicos** ou da fila A01 Consultiva/APCD (Jundiaí) → R10 Supradente → C01 Odonto Consultoria.
- **R07 Mazone**: https://www.jundiaionline.com.br/guia/saude/mazone-odontologia-1407-26066 mantém descrição de guia e WhatsApp (11) 96428-2451, mas não estabelece em fonte própria que a empresa é distribuidora/representante. A semelhança com MANZO Odontologia não é prova de identidade. **HOLD escopo**.
- **R09 Ética Produtos Médicos e Odontológicos**: sem fonte primária estável que resolva telefone/cidade/função; **HOLD**.
- Os 30 são **oportunidades históricas**, não 30 representantes individuais qualificados, conversas realizadas ou parcerias aceitas.
- Nenhum novo ID, nenhum contato duplicado, nenhuma ação de aquisição de dados pessoais.

## 4. Gmail — leitura efetiva na conta conectada
- Perfil autenticado: `nexusia69@gmail.com`.
- Reconstruída a coorte dos **50 emails originais** #180 pela busca `in:sent after:2026/10/27 before:2026/11/01 NEXUS`: 53 SENT retornados; retiradas **3 campanhas externas** (RD Saúde / FGM / Sicoob), preservando **50 mensagens originais** (incluindo registros da #67).
- `batch_read_email_threads` nas 50 mensagens: **50 threads / 52 mensagens / zero erros / zero threads truncadas**. Respostas anexas históricas: **Cantina Jundiaiense 05/11 = negativa humana**, **Grupo Madero = DSN de falha técnica**, nunca interessados.
- Busca `in:anywhere after:2026/11/11 -in:sent`, **paginada integralmente, incluindo spam**, examinou **124 recebimentos** (2 páginas), com automações/marketing de plataformas e uma DSN de `partners@ommed.com` em **15/11**, ligada a **campanha complementar fora da coorte #180**. Nenhuma **nova resposta humana** patrocinadores/parcerias/abordagens de clínicas NEXUS encontrada nesse recorte.
- **Bounces históricos da coorte:** Eccho e Madero (registrados previamente), sem qualquer incremento de interessados. Não inferir que 50 SENT = 50 entregas; não enviar novamente por silêncio.
- Não incluir as mensagens enviadas, autorespostas RD Saúde, notificações, DSNs e campanhas de clínicas no contador de interessados. **Sem comentário redundante de zero na issue #180.**

## 5. Cartão operacional Úrsula — condicional, não enviado
**Prioridades de preparação preservadas:**
- **A01 Consultiva/APCD** (Jundiaí): WhatsApp institucional (11) 93905-2840, fonte https://www.apcd.org.br/beneficios/consultiva-contabilidade ; roteiro “Olá! Sou Úrsula, do Projeto NEXUS, do Lucas. Estamos ouvindo profissionais que atendem dentistas para entender problemas gerais de agenda e atendimento. Vocês têm alguém que poderia responder duas perguntas rápidas, sem informações de clientes ou pacientes?”
- **R10 Supradente** (SP): contato institucional via https://supradente.com.br/ ; canal e pessoa responsáveis por pesquisas ainda a confirmar; mensagem de pesquisa sem pedir venda ou carteira de clientes.
- **C01 Odonto Consultoria** (SP): https://odontoconsultoria.com.br/ ; solicitar somente conversa sobre problemas de operação de clínicas.
**Questões para quem aceitar:** (1) Vocês conversam com quem administra as clínicas? (2) Qual problema genérico de faltas, cancelamentos ou agenda é mais relatado? Não pedir nomes, telefones ou prontuários de pacientes.

**A07 VisionTax, só se eventual revisão expressa do HOLD:** “Olá, equipe VisionTax! Sou Úrsula, do Projeto NEXUS. Estamos ouvindo profissionais contábeis que atendem clínicas odontológicas sobre desafios administrativos gerais. Existe um canal de pesquisa setorial, diferente da contratação de serviços, ou alguém apropriado para responder duas perguntas, sem dados de clientes e sem apresentação de tecnologia interna? Se não for pertinente, agradecemos e encerramos.” **NÃO ENVIAR agora**.

**Ligação condicional (≤30s):** “Bom dia, sou Úrsula, do Projeto NEXUS. Enviamos uma mensagem de pesquisa sobre agenda e atendimento odontológico. Há alguém que possa responder duas perguntas breves? Se não for oportuno, não insistiremos.”
**Regra:** primeiro WhatsApp individual **após linha comercial autorizada e aprovação do contato**, registrar horário/envio; aguardar **dois dias úteis completos sem resposta ou recusa**, sem contar o feriado nacional de **sexta 20/11/2026**; ligação humana somente após **autorização separada**, em horário comercial. Prazo D+2 **não começou** porque nenhum D0 foi enviado.

## 6. Executado x planejado / bloqueios
**Executado:** fonte primária A07 reaberta e qualificada; destinos WhatsApp analisados sem disparo; fontes de R07/R09 rechecadas; duplicidade revisada nos históricos; Gmail coorte 50/50 e recebidos 124 paginados; roteiros preparados e evidências versionadas.
**Planejado, NÃO executado:** levantar interlocutor institucional A07 sem transmitir segredos; resolver R07/R09 por fontes independentes; orientar Úrsula com lote curto A01/R10/C01; avaliar respostas futuras.
**Bloqueios:** número/linha comercial NEXUS para abordagem, consentimento/autorização por empresa, decisor correto, concorrência A07, escopo R07/R09. Nenhuma mensagem, ligação, gasto, proposta vinculante, aceite ou treinamento humano nesta rodada; não atribuir execução a agentes distintos.
