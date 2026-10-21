# NEXUS — leitura Google integrada à disponibilidade local (sem rede)

**Data:** 21/10/2026. **Branch:** `chat/nexus-six-fronts-20261021`; PR #26. **Natureza:** piloto **offline** com eventos e credenciais fictícios.

## Entrega

- `nexus_adaptacao/google_scoped_refresh_offline.py`: composição do leitor de eventos Google exclusivamente por calendário/clínica/profissional/unidade com o `GoogleReadOnlyGate` e o estado `DurableAgenda`. Exige `page_loader` falso explicitamente injetado — não chama o Google real nem obtém OAuth por conta própria.
- Verifica ANTES da leitura: identidade exata da clínica, aprovação de operador/consentimento simulados, integração não pausada, mapeamento completo dos calendários autorizados, fuso e validade da credencial (incluindo margem de 2 minutos). Não usa calendário `primary` por atalho nem confunde inexistência de eventos com criação de vagas.
- A janela coberta de cada leitura corresponde aos **slots futuros que já existem** no NEXUS para o profissional/unidade, limitada a 46 dias. O leitor devolve somente bloqueios, não informações de pacientes.
- `GoogleReadOnlyGate` valida todas as agendas e só substitui os bloqueios numa transação completa. Falha de uma agenda = rollback dos bloqueios antigos, sem oferta de vaga deduzida de resposta parcial.
- `tests/test_google_scoped_refresh_offline.py`: **17 novos testes** para slot ocupado desaparecendo das opções, liberação posterior, duas agendas, escopo por profissional, clínica separada no mesmo banco, paginação incompleta, credencial vencida, falta de consentimento, transporte fictício obrigatório e ausências de mensagens/escrita Google.
- **Evidência:** commit `85607ee1498f807e1f575acca03096fcbbd8c33b`, https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/39657922353, **2.753 testes aprovados / 103 módulos**.

## O que falta para uso operacional

1. **Configurar o aplicativo Google OAuth da empresa:** projeto controlado pelo proprietário, tela de consentimento, usuário de teste, `client_id`, `client_secret`, redirect HTTPS correto. Verificar termos e possíveis custos antes de habilitar qualquer recurso pago.
2. **Backend privado independente da demo:** sessão autenticada do proprietário/representante da clínica, callback oficial, troca de code/PKCE no Google, verificação da autorização e identidade retornadas, refresh token em cofre e revogação. A conta Google conectada ao ChatGPT não se converte automaticamente em OAuth do NEXUS.
3. **Restrição de leitura:** escopo mínimo `calendar.events.readonly`; o Google concede escopo no nível da conta, não em uma única agenda. Antes de cada GET, a aplicação deve comparar clínica, agenda, profissional e unidade com uma allowlist administrada no backend. Preferir uma conta Google dedicada ao calendário `NEXUS — TESTES`.
4. **Horários cadastrados:** definir escalas, serviços, duração, intervalos, feriados, prioridades por dia/horário e regras de confirmação. O NEXUS só pode oferecer horários explicitamente cadastrados e reconciliados; não presumir que um calendário sem eventos tenha disponibilidade.
5. **Operação real:** gravação de eventos exige consentimento separado, escopo mínimo adequado a escrita, validação contra corrida, restauração de backup, alerta de indisponibilidade e fluxo de confirmação humana. Não está liberada nesta etapa.
6. **Meta e Claude:** WhatsApp real requer webhook e inbox criptografado de produção (o atual aceita exclusivamente fixtures). Qualquer chamada Claude paga de desenvolvimento exige aviso, estimativa e aprovação explícita do proprietário antes de execução.

## Regras mantidas

- Briefing do profissional contém **somente** motivo da consulta, primeira consulta/retorno e exames (se sim, quais). Não misturar dados de cadastro, históricos ou contatos.
- Agendamento usa opções de um clique após consultar vagas confirmadamente configuradas. Seleção não é confirmação final.
- Preço ao cliente é por **clínica e faixa de pacientes únicos atendidos**, não por mensagem/token/profissional.

**Zero chamadas Claude, zero créditos pagos consumidos nesta rodada, zero pacientes reais, zero gravações no Google Calendar, zero envios Meta e nenhuma publicação no Render.** A PR permanece draft, sem autorização para produção.
