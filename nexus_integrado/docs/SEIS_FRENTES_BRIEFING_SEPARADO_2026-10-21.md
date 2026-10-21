# Assistente NEXUS — Rodada consolidada em seis frentes

Data: 21/10/2026. Branch: `release/nexus-offline-pilot-candidate-20261021`, PR #25 (rascunho contra `main`).

## Áreas coordenadas

1. **Segurança e estabilidade** — autenticação e isolamento de dados são pré-requisitos externos à demonstração; a prévia de briefing não incorpora notas confidenciais, contatos ou indicadores do histórico.
2. **Agendamento e recuperação de vagas** — mantém a prova durável de cancelamento e a verificação exata do horário antes da oferta fictícia, com confirmação posterior obrigatória. Não implica vaga livre no Google real.
3. **Integrações e implantação** — o Render mantém sua versão fictícia isolada; o código do candidato não foi implantado lá. A leitura de Google via conector ChatGPT não substitui OAuth do servidor; a simulação de WhatsApp não envia mensagens.
4. **Cobrança e custos** — cenário por **clínica e paciente único atendido**, nunca por profissional, mensagem ou palavra. Controle interno de gastos e reconciliação mensal permanecem em simulador sem faturas.
5. **Captação comercial B2B** — validação de adequação, autorização de contato e margem, sem mensagens a empresas ou alegação de aquisição de clientes.
6. **Atendimento e experiência do profissional/paciente** — **mudança concreta desta rodada** no painel de briefing e na coleta de informações sobre exames.

## Detalhes da sexta frente

### Brevíssimo resumo para o profissional

O resumo principal do painel `painel.resumo` e a prévia `resumo_whatsapp` contêm **exatamente três campos**:

- `motivo`: motivo informado pelo paciente;
- `retorno`: indicação de primeira consulta ou retorno;
- `exames`: se tem exames e, em caso afirmativo, quais foram nomeados.

O histórico agregado (`consultas_realizadas`, cancelamentos, reagendamentos e faltas) foi movido para uma **aba independente `historico`**. As consultas, alterações, plano/convênio e notas do profissional permanecem em áreas separadas; a prévia curta não as mistura. O painel local possui sete abas em vez das seis anteriores e os indicadores de histórico só são renderizados quando a aba correspondente está aberta.

### Coleta conservadora de exames

Quando o paciente diz apenas “sim”, “tenho exames”, “sim, tenho exames”, “vou levar exames” etc., o briefing **não fica pronto** até que a recepção peça “Quais exames você pretende apresentar?”. Se diz “não sei”, “talvez” ou “a confirmar”, a pergunta sobre a existência de exames continua pendente. Se diz “Raio-X e ultrassom”, esse relato pode aparecer como descrição, sem inferência clínica. A análise é de frases de exemplo **fictícias** e não substitui atendimento humano nem processamento clínico.

### Testes

Novos cenários nos arquivos `test_briefing_view.py` e `test_briefing_server.py` verificam: respostas afirmativas vagas, incerteza, exame nomeado, isolamento da nota profissional, apenas três campos no resumo, histórico em aba separada, e UI que não exibe métricas na área de briefing.

## Cuidados

A demonstração é offline, utiliza dados sintéticos e não executa IA clínica, diagnósticos, agendamento real, escrita no Google, envio WhatsApp ou cobranças. Pacientes reais exigirão LGPD, autorização, segregação multi-clínica, logs e segurança de servidor. O texto curto não cria nem revela histórico clínico completo.

**Não mesclar automaticamente em `main`, não atualizar o Render com o backend completo, não enviar mensagens a clientes/pacientes reais e não alterar NÁUTILOS.**
