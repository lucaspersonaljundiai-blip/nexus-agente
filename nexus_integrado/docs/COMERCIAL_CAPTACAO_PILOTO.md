# Estratégia de aquisição B2B com consentimento e teste de preço

**Foco inicial:** pequenas/médias clínicas de atendimento especializado com agenda, elevado número de conversas por WhatsApp e vagas perdidas por cancelamentos. Não confundir proposta comercial com serviço pronto para uso.

## Segmentos prioritários para entrevista

1. Fisioterapia e reabilitação: alto índice de sessões recorrentes; oportunidade de antecipação e preenchimento de vaga.
2. Odontologia: horários por procedimento/recurso, profissionais múltiplos.
3. Consultórios médicos com agenda complexa e retorno; proteger dados sensíveis e não automatizar decisão clínica.
4. Psicologia, nutrição, fonoaudiologia, estética: regras de duração, consentimento e preparo variam.

## Funil auditável (sem envio automático)

`fonte pública/licita → gestor permite contato → diagnóstico agendado → coleta agregada de volume de pacientes atendidos/mês + horas ociosas → apresentação de demonstração fictícia → oferta transparente de observação sem mensagens a pacientes → piloto técnico autorizado → proposta/contrato → cliente ativado`.

**Registre apenas dados de negócio e permissões**, não listas de pacientes, conversas, exames ou motivo clínico. Não confundir `lead identificado` com `lead contatado`, `reunião` ou `cliente`. A pontuação do módulo `lead_qualification.py` considera volume de contatos, vagas ociosas documentadas, agendamento manual, calendário pré-existente e participação do decisor. `decision_maker_opted_in=False` impede ação recomendada de convite.

## Perguntas para diagnóstico (respostas quantitativas)

- Quantos pacientes diferentes sua equipe responde por mês? Qual a sazonalidade?
- Quantas consultas canceladas deixam de ser repostas no mês?
- Quanto tempo sua equipe gasta por dia só combinando dia/horário?
- Quantos profissionais e recursos compartilham uma ou mais agendas?
- Quais problemas de agenda têm maior custo financeiro ou reputacional?
- Existem regras explícitas de consentimento, privacidade e acesso ao Google Agenda/WhatsApp?
- Quanto valeria recuperar X vagas/mês sem prejudicar pacientes ou a equipe?

## Teste comercial estruturado

- Primeiras entrevistas: validar problema e quantificar dor, sem apresentar preço como definitivo.
- Observação gratuita de 30 dias **sem contatar pacientes**: somente diagnóstico de agenda com dados agregados/autorizados; medir cancelamentos, espaços vagos e volume de contatos estimado; custos reais de provedores ainda são hipótese.
- Demonstrar o fluxo completo com pacientes fictícios, duas clínicas fictícias e cancelamento em cascata.
- Testar propostas hipotéticas de franquia e excedente com transparência. Pedir avaliação de valor, percepção de excedente, possibilidade de pagar e objeções. Desconto fundador, se vier a existir, terá prazo/limites explícitos.
- Medir taxas por etapa: permissionados/identificados, reuniões/permissionados, pilotos/reuniões, contratos/pilotos, churn e custo de atendimento por clínica.

## Sem promessas inválidas

Não afirmar integração real com WhatsApp/Google, disponibilidade 24/7, economia percentual certa ou ROI garantido antes de evidência. Não enviar prospecção massiva automatizada ou alegar clientes inexistentes. O foco é demonstrar valor técnico com dados fictícios antes da ativação comercial.
