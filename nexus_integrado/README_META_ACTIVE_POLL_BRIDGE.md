# NEXUS — WhatsApp / enquete ativa: ponte offline (21/10/2026)

**Somente simulação local com dados fictícios.** Este componente não executa requisições para Meta, não envia mensagens, não reconhece agendamentos, não consome API paga de IA e **não deve receber webhooks reais**.

## Fluxo exercitado

1. O NEXUS gera um menu com `plan_interactive_menu` e sela o seu contexto com `seal_menu_context` (clínica, contato, opções e validade).
2. `OfflineMetaActivePollBridge.register_fictional_outbound` cria um vínculo **fictício** entre o token do menu ativo e um identificador `wamid` de saída. Esse método **não prova entrega**, não consulta a Meta e não deve ser usado como comprovante de envio.
3. `receive_signed_fictional_reply` valida o HMAC dos bytes originais e interpreta uma única resposta de botão ou lista em memória, sem expor o corpo em resultados ou logs.
4. Confere a clínica pelo ID do número configurado; vincula o remetente à identidade da enquete, ao `context.id` de saída e ao identificador da opção. Rejeita clique antigo, fora do prazo, não ofertado, de outro contato ou de outra clínica.
5. Na **mesma transação SQLite**, verifica a geração ativa, o vínculo com a mensagem de saída e o histórico de respostas. Registra somente **HMACs/digests**, evitando duas escolhas distintas para a mesma enquete e mantendo idempotência após reinício.
6. Retorna `requires_second_click` para uma escolha normal; isso **não** confirma consulta. Navegação retorna `refresh_menu` e não agenda nada.

O cadastro fictício de uma mensagem outbound e a ativação de uma enquete ainda não são uma transação única. A verificação transacional no clique falha fechada se houver supersessão/corrida, mas a integração distribuída com transporte real exige revisão própria.

## Proteções e limitações

- Um ID de saída só pode pertencer a uma combinação de clínica, contato e token; um mesmo token não pode ser ligado a dois IDs de saída.
- O identificador Meta de entrada também é vinculado à mesma resposta; replay alterado é recusado.
- O armazenamento é local e pseudonimizado, mas **não** possui autenticação de operador, identidade real de paciente, consentimento LGPD validado, KMS, retenção LGPD revisada, fila autenticada ou exatamente-uma-vez distribuído.
- Assinatura válida do webhook **não** comprova quem está segurando o telefone nem consentimento.
- Este módulo não comprova recebimento/aceite da Meta e **não autoriza responder HTTP 200 a um webhook real**. O contrato de pré-produção HTTP ainda permanece fechado, retornando 503 para POST.
- Não ocorre escrita no Google Agenda, cobrança por paciente, envio Meta ou contato com pessoas reais.

## Testes

Em `nexus_integrado`, executar:

```bash
python -m unittest discover -s tests -p 'test_meta_offline_active_poll_bridge_20261021.py' -v
```

Cobertura: clique legítimo, replay, mensagem desconhecida, clinic/contact mismatch, enquete substituída, colisão de ID, opção não ofertada, HMAC inválido, concorrência, hora antiga/futura, expiração, mensagem de texto, reinício, privacidade, navegação e isolamento multiclínica.

**Próximo gate real:** comprovar ID de mensagem enviada através de saída autorizada/durável e conciliação segura com a Meta; verificar consentimento, identidade e janela de atendimento; confirmar que o evento entrou em inbox criptografada com worker autenticado; só então conectar o fluxo de agendamento real com dupla confirmação e revalidação Google.
