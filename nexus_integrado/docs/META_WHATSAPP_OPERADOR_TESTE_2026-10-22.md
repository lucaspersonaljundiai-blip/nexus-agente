# NEXUS — Operação manual isolada do WhatsApp de teste

**Somente laboratório da Meta. Não usar com contatos/pacientes reais.**

O módulo `nexus_adaptacao.meta_test_operator_cli` cria uma forma explícita de
inspecionar a preparação da integração e, *apenas com autorização independente
e configuração privada*, solicitar uma única resposta fixa de laboratório.
Ele **não instala um endpoint público**, não cria mensagens automaticamente,
não consulta agendas e não executa a Meta durante a inspeção padrão.

## Inspeção sem efeitos colaterais

Em um terminal autorizado com o código e ambiente do laboratório:

```bash
cd nexus_integrado
python -m nexus_adaptacao.meta_test_operator_cli
```

- Mostra somente informações booleanas de configuração.
- Não lê nem imprime valores de tokens, senha/URL do banco, número remetente,
  assinatura ou conteúdo de mensagens.
- Não abre conexão com Meta nem PostgreSQL, não modifica dados ou flags.
- **`credentials_rotated_verified=false` é intencional**: verificar presença
  de uma credencial não demonstra que foi rotacionada.
- `provider_subscription_verified=false` e `database_commit_verified=false`
  exigem evidência externa; nenhum `true` fictício é emitido.

## Dependências para ensaio real (ainda pendentes)

1. **Girar senha Postgres e token de verificação já expostos no histórico**,
   por meio dos painéis privados; nunca enviar segredos ao chat/arquivo/log.
   Configurar somente `Internal Database URL` na variável privada do Render.
2. Confirmar App Secret Meta no ambiente privado, remetente permitido e
   `Phone Number ID` **do número de teste**, não número comercial.
3. Confirmar que o programa está rodando no ambiente com acesso ao banco e
   que o evento inbound assinado `NEXUS TESTE` do remetente permitido foi
   persistido; Meta deve estar inscrita em `messages` somente nesse piloto.
4. Obter **autorização operacional expressa** do proprietário para uma única
   mensagem de saída, validar custos e habilitar as flags independentes:
   `NEXUS_META_SANDBOX_ACK`, `NEXUS_META_REPLY_ONE_SHOT_ENABLED`,
   `NEXUS_META_OUTBOUND_OPERATOR_APPROVAL`, além do probe de laboratório.
5. Somente num terminal privado autorizado e durante o prazo de 15 minutos
   após o recebimento técnico confirmado, executar:

```bash
python -m nexus_adaptacao.meta_test_operator_cli --send --confirm NEXUS-TESTE-ENVIO-UNICO
```

Sem o texto exato e todas as travas, a operação é recusada. Mesmo quando a
Meta aceita, **entrega não está comprovada**: inspecionar recibo técnico.
Em resultado incerto, **não reenviar**; deve-se reconciliar manualmente.
Não repetir a mesma tentativa em falhas ambíguas.

Após o ensaio, desligar flags de envio/recebimento e retirar assinatura Meta
se não houver mais testes. Nunca conectar esse comando à rota WSGI pública.

## Limites

Este comando não acessa o painel Meta, não rotaciona credenciais, não altera
configuração Render, não autentica o titular, não verifica o consentimento
LGPD e não transforma o protótipo em produção. Plano de banco gratuito pode
expirar e não é adequado para dados de pacientes.
