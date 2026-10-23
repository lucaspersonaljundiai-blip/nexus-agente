# Webhook e recibos com PostgreSQL real

Dois executores independentes criam clusters PostgreSQL 16 descartáveis.
Cada conjunto preserva a fonte original em package/ e valida hashes antes e
depois dos testes. O launcher rejeita root, exige opt-in e não aceita DSN.
Nenhum módulo do aplicativo publicado é alterado.

- Recibos: nove casos originais do PR #41, SHA fbe9a49ff29c1f709c9ee306d1518209ff831e0e.
  Vínculo/recibo concorrentes, deduplicação, visibilidade após commit, rollback,
  isolamento clínica/contato e reconciliação de órfãos. O runner original exige
  loopback TCP 127.0.0.1:55441 e um cluster privado marcado. Role de fixture é
  administrativa; não comprova least privilege nem restart desse ledger.
- Webhook: snapshot parcial exato do deploy d74c1ca5799f0d788c6a2b5f5ff10f282f723c85.
  Dez testes com PostgreSQL e chamada WSGI em processo: HMAC, commit antes do ACK,
  repetição concorrente, colisão com rollback integral, falha de permissão sem ACK,
  remetente/rota incorretos, restart com replay e os dois smokes familiares
  existentes. PostgreSQL usa somente socket Unix privado. Meta é bloqueada.

O estado HTTP do Render é verificado separadamente. Eventos/recibos aqui são
sintéticos, assinados com chave fictícia. Não há mensagem real, token Google,
consentimento, alteração Calendar, migração Render ou publicação do OAuth.
Não somar esses casos à evidência de integração ponta a ponta com provedores.

Resultados terminais, logs sanitizados e desligamento confirmado dos clusters
são exigidos. Um workflow criado, sozinho, não é prova de aprovação.
