# NEXUS — Recuperação operacional supervisionada (P0)

**Ambiente:** WEB LAB, sem acesso direto a produção. Este procedimento não concede
permissões, não cria consentimentos e não faz START automático.

## 1. Pré-condições

- Confirmar serviço e SHA implantado no Render antes de usar qualquer diagnóstico.
- Revisar as PRs #210 e #211, validação focal, confidencialidade dos logs e
  efeitos incertos da tentativa de START anterior.
- Autenticar o operador por login autorizado; não coletar cookies, CSRF,
  códigos de autorização, tokens, URLs de callback ou dados de pacientes.
- Abrir o painel por URL canônica sem query. Utilizar **Verificar preparação**.
  Este GET não deve criar registros de operação de fence, reservas ou eventos.

## 2. Como interpretar o gate exibido

| Categoria fixa | Próxima ação autorizada |
| --- | --- |
| `session_unavailable` | Validar identidade/sessão no fluxo oficial. Não copiar cookie nem forjar sessão |
| `reply_privileges_unavailable` | Conferir o principal restrito `nexus_pilot_runtime_v1`, privilégios efetivos e tabelas por inspeção privada; não conceder permissões amplas |
| `calendar_read_authorization_unavailable` | Conferir política READ, binding clínico e consentimento vigente; se precisar OAuth, fazê-lo uma vez, no fluxo autorizado |
| `pilot_window_unavailable` | Conferir relógio do banco, duração de 7200s, run ID, período futuro e cobertura da sessão; nova janela só por procedimento administrativo específico e aprovado |
| `fence_requires_private_reconciliation` | Verificar read-only: estado do fence, READY até, geração, operações ativas/UNKNOWN, owner e vínculo; não retomar worker nem renovar/cancelar operações automaticamente |
| `preliminary_checks_passed` | **Não é aprovação para START.** Exige checagem integral de credenciais e políticas READ/WRITE, janela, reconciliação e sessão válida |
| `readiness_unavailable` | Registrar apenas código/etapa sanitizada; diagnosticar configuração em canal privado e sem exceções/segredos |

## 3. Critérios para eventual novo START

Todos precisam ser verificados pelo responsável técnico e operador: inexistência
de resultado externo incerto que exija reconciliação, autorizações e janela
vigentes, política de escrita e credenciais com cobertura suficiente, worker
fenced corretamente quando habilitado, principal PostgreSQL mínimo, sessão
autenticada. Um único START legítimo deve ser correlacionado com SHA, instância
e logs sanitizados, sem assumir sucesso pela resposta do navegador.

Depois de START 200, testar apenas no ambiente autorizado e com participantes
fictícios, confirmar idempotência e consistência entre ledger PostgreSQL e
Google Calendar antes de qualquer comunicação real.

## 4. Segurança e reversão

- Nunca habilitar CREATE, alterar RLS/grants, expor IP allowlist, renovar
  credenciais ou reiniciar worker como atalho para passar nos gates.
- Nunca inferir que um HTTP 503 significa que não houve efeitos parciais.
- Se a implementação da pré-verificação falhar no laboratório, parar somente
  a nova alteração, preservar os registros e reverter o SHA do deploy apenas
  com autorização específica; o desenvolvimento geral pode continuar.
- A PR #211 é incremental sobre a #210: validar SHA exato da combinação,
  não acionar `trigger_deploy` de uma branch desatualizada.
