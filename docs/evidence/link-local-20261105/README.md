# LINK no Windows e recibos de conversas

Em 5 de novembro de 2026, o broker da revisão `5cd4431d6352f4b3e6fc11b8fccd74096189ac6b` passou por quatro ensaios em loopback no Windows 10 build 19045, com Python 3.14.10 e `websockets` 16.0. Todos os participantes desses ensaios eram processos de teste fictícios.

| Ensaio | Resultado |
|---|---|
| Reinício do processo com trabalho pendente | A mensagem foi entregue após reinício e o ACK persistido foi relido. |
| Pedido e resposta entre três processos | O pedido retornou ao coordenador após a passagem pelo executor. |
| Duplicata e reconexão do SDK | O mesmo pedido manteve uma entrega. Uma troca de conteúdo com o mesmo ID foi recusada. |
| Três conexões simultâneas | 93 respostas para 93 pings em 30,039 s. Mediana de 12,343 ms. |

Os dados temporários do ensaio foram removidos. A análise de sintaxe dos quatro scripts Windows encontrou zero erros. A instalação permanente e a inicialização após logon ou reinício da máquina continuam pendentes. [Resultado do broker](windows-broker.json) · [Análise de sintaxe do PowerShell](powershell-parse.json)

Em uma operação separada, a sessão Desktop enviou dois pedidos aos chats originais do Analista e do LINK. A leitura oficial de cada conversa mostrou o `userMessage` exato e uma resposta com a mesma correlação no turno concluído. O operador registrou ambas como `correlated_response_observed` no armazenamento de recibos existente. A releitura local confirmou os hashes e três etapas por pedido, totalizando seis registros. Os pedidos solicitavam confirmação de recebimento por correlação e nenhum deles estabelecia uma linha de ACK semântico.

A suíte do verificador publicado passou em 15 de 15 testes com uma cópia temporária do escritor real. Com o escritor ausente, 12 testes passaram e três foram marcados como ignorados. Os dois pedidos oficiais foram mediados pela sessão Desktop. O circuito autônomo entre o broker do Windows e o chat original da Skynet segue sem comprovação. Os IDs e o conteúdo das conversas permanecem em armazenamento privado. [Verificador e instruções](../../../tools/link_app_receipts/README.md)
