# Recibos do aplicativo para o LINK

Este verificador opcional acompanha o despacho feito pela interface oficial do aplicativo. O processo autorizado envia o pedido com `send_message_to_thread` e obtém o turno com `read_thread`. O verificador compara a resposta dessa leitura com o texto original enviado. A procedência depende do processo que obteve a leitura. Um JSON entregue separadamente permite conferir consistência, mas não autenticar sua origem.

A entrada UTF-8 tem duas partes. `request` contém `thread_id`, `correlation_id` e `prompt`. `read_thread` contém `thread.id`, `thread.kind` e `turns` na estrutura retornada pelo aplicativo. Preserve o texto, os tipos e IDs dos itens, a ordem, os campos `status`, `error` e os indicadores de truncamento. Preserve pedidos intermediários no mesmo turno. Veja o exemplo fictício em `fixture()` de `test_app_receipts.py`.

Na raiz do repositório, defina `$projecao` com o caminho do arquivo privado. O comando apresenta a prévia e aceita também JSON pela entrada padrão.

```powershell
python -I -B tools/link_app_receipts/app_receipts.py observe --input-file $projecao
```

Para persistir, defina `$writer` com o caminho do `receipt_store.py` do canal local existente. O verificador aceita apenas os bytes da versão examinada, identificada por `WRITER_SHA256`. O escritor usa a tabela `app_receipts` em `data/app-receipts.sqlite`, separada da fila do broker. Cada etapa recebe uma chave imutável `link.app.v1.<correlação>:<estado>`. As escritas guardam IDs e hashes. Repetir a mesma observação preserva o recibo. Um conteúdo conflitante produz erro.

```powershell
python -I -B tools/link_app_receipts/app_receipts.py prepare --input-file $projecao --persist-with $writer
if ($LASTEXITCODE -ne 0) { throw 'Pedido recusado' }
python -I -B tools/link_app_receipts/app_receipts.py observe --input-file $projecao --persist-with $writer
```

| Estado | Evidência |
|---|---|
| `unconfirmed` | Pedido registrado com o destino e o hash do texto. |
| `observed` | O `userMessage` contém o texto exato do pedido no UUID de chat esperado. |
| `correlated_response_observed` | O mesmo turno terminou e contém um `agentMessage` posterior com a correlação, texto completo e ID distinto. A resposta pode recusar o pedido. |
| `explicit_ack_line_observed` | A primeira linha da resposta coincide com o marcador opcional `request.ack_line`, especificado no prompt original. |

Para interpretar a decisão do agente, consulte a resposta no aplicativo. A integração autônoma do broker com os chats originais continua pendente. Os pedidos e as respostas usados nas verificações ficam sob custódia local.

```powershell
$env:LINK_RECEIPT_STORE_SOURCE = $writer
python -I -B tools/link_app_receipts/test_app_receipts.py -v
```

Os três testes de persistência copiam somente o escritor examinado e usam bancos temporários. Quando a variável estiver ausente, a suíte marca esses três casos como ignorados.
