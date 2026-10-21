# NEXUS — autorização explícita de créditos Claude (somente offline)

Data: 21/10/2026. Entrega no branch chat/nexus-six-fronts-20261021 (PR #26), sem uso real da Anthropic.

## Regra acordada com o proprietário

Antes de qualquer operação que POSSA consumir créditos pagos, exibir finalidade, custo estimado, quantidade de chamadas e dados envolvidos; pedir autorização explícita. A instrução geral de continuar o desenvolvimento NÃO é consentimento permanente para gastar. Sem aprovação: bloquear.

O módulo nexus_adaptacao/paid_ai_call_approval.py implementa um contrato de simulação: banco SQLite local, nenhuma rede, nenhuma chave de API, nenhum dado de paciente. A negativa é padrão.

Passos de uma futura integração:
1. Gerar um identificador opaco único de operação (ai- seguido de 32 caracteres hexadecimais).
2. Exibir estimativa conservadora, modelo escolhido, finalidade permitida e máximo permitido para essa chamada. A aprovação do proprietário deve ser separada para cada operação, com prazo máximo de 24 horas e limite inicial de US$ 5 por chamada. O contrato registra apenas três finalidades administrativas: administrative_faq, interpret_scheduling e draft_admin_reply. Não autoriza decisões clínicas.
3. O backend autenticado registra aprovação e reivindica atomicamente uma única tentativa.
4. Após uma tentativa (inclusive resultado ambíguo), a autorização não pode ser reutilizada; conciliação deve verificar qualquer cobrança sem repetição automática.

Atenção: o parâmetro booleano owner_explicitly_authorized_upstream é uma atestação interna, NÃO um login. Nunca disponibilizá-lo em formulário/rota HTTP, nem confiar em declarações de paciente ou LLM. O relógio também deverá ser do servidor. O SQLite atual não substitui transações e auditoria de produção.

## Testes e limites

O teste tests/test_paid_ai_call_approval.py aborda padrão bloqueado, consentimento explícito, finalidade e modelo vinculados a cada autorização, segregação por clínica, custo, validade, concorrência, reabertura do banco, ausência de campos clínicos e de chaves.

NÃO há integração com a API Anthropic, não há checagem de saldo real e nenhuma chamada foi realizada. A reivindicação claimed significa apenas que a autorização local foi consumida, não que o provedor cobrou.

## Política financeira sem mudar o plano do cliente

Cliente NEXUS: uma assinatura por clínica + faixa de pacientes únicos atendidos pelo assistente; excedente por paciente após a franquia. Não cobrar por mensagem/token/profissional.

Operação NEXUS: custos de Anthropic, Meta e infraestrutura são internos, com previsão, limite financeiro global e por clínica, alertas, reconciliação autenticada, escolha econômica de modelos e interrupção segura.

## Bloqueios antes de ativar IA real

- Identificar conta provedora, saldo e política de recarga automática; não contratar nem comprar créditos sem autorização.
- Implementar autenticação forte do proprietário, orçamento global atômico, permissões por clínica e segredos em cofre.
- Conferir preços do provedor antes de estimar, limites e recibos reais; evitar indisponibilidade e replay.
- Validar LGPD, base legal, contratos, minimização e retenção de dados; não enviar prontuário ou dados pessoais/sensíveis nesta etapa.
- Completar OAuth Google e webhook Meta oficiais em ambiente seguro, depois E2E fictício supervisionado.
- Revalidar a segurança do mecanismo antes de conectar transportes externos.

Nenhuma alteração de agenda, WhatsApp, Render, cobrança ou projeto NÁUTILOS.
