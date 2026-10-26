# Expiração entre admissão e consumo — 26/10/2026

Base de produto: PR135 f82748085cf00735b61726fbb551326b3f3332a5, reconfirmada.
Complemento da branch de revisão b308896, não incorporado à PR135.
Aviso prévio #79/6412050902. Hipótese AT066 #134/6411929609.

## Resultado
1 unittest focal PASS (0,106 s local). Reutilizados setup/HTTP fake/assinatura Ed25519 do vetor público RFC8032 da suíte original, sem executar seus testes.
Treze arquivos originais locais conferidos por SHA-1 de objeto Git.
SQLite temporário real; HTTP exclusivamente fake; nenhuma rede, credencial de implantação ou provedor.

O wrapper chama enqueue original e verifica pending; só depois avança o relógio do pai para valid_until. O segundo check original da bridge gera command_validity_denied.
Consumo e worker instrumentados com falha se chamados: ambos zero chamadas. Uma chamada GET simulada para fonte, zero POST.
Banco: 1 command_binding sem resultado/ACK, 1 link_tasks com state=pending, 0 link_event_receipts e 1 external_delivery com state=received, body=NULL e comment_id=NULL.
status pelo mesmo ID retorna pending_expired. reconcile retorna publication_not_attempted, sem nova chamada HTTP e sem alterar o snapshot integral das quatro tabelas.

## Interpretação
O bloqueio de execução vencida funciona nesta borda. A rejeição não significa ausência de admissão persistida: há pendente expirado a tratar. Nenhuma duplicação, bypass ou defeito de segurança foi demonstrado.
A reconciliação de publicação não resolve nem apaga esse pendente. Skynet/LINK devem definir retenção e recuperação explícitas pelo mesmo ID antes de ativação. Não gerar novo ID, renovar autorização, apagar linhas ou reinvocar automaticamente por inferência.
Sem alteração de runtime/bridge/storage; não houve deploy, dispatch ou PG clínico. Canal entre executores reais continua não comprovado.

Reprodução:
python -B -m unittest -v tools.morpheus_lab.test_admission_expiry

HEAD laboratório: c2d1646eef5079707abad11f86fe20a087cea07c.
Deploy clínico live: dep-dbeigrjncjis73ec1d1g / d7a121122a9cde6e840c9e4c8a10db27bee01b7a.
