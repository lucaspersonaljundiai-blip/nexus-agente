# NEXUS — checkpoint de programação do piloto

## Rodada inicial de 24/10/2026

Responsável: Morpheus/Work. Branch: `morpheus/pilot-flow-20261024`.
Base imutável: `main@7b14d266105c07a5d16e96629c30890a55552ada`.
Reserva: #46, comentário 6379712344. O SHA desta entrega é o commit que
introduz este documento; consultar o HEAD remoto antes de retomar.

Entregue: prioridade opcional à lista de espera compatível no motor local.
Antes, o seletor preferia pacientes já agendados. Com
`CascadeEngine(agenda, refresh=trusted_refresh, waiting_list_first=True)`,
seleciona primeiro quem não tem consulta ativa e está aguardando uma nova.
Consentimento, serviço, profissional, unidade, horários e demais critérios
existentes continuam necessários. Se ninguém da espera for elegível ou puder
receber uma oferta, tenta os pacientes já agendados.

A ativação fica em `cascade_candidate_policy`, por clínica, na mesma base
SQLite da agenda. Abrir outro worker sem a flag não desativa a política.
Workers já construídos também consultam a política na próxima transação.
Não existe operação de desativação neste patch. Ofertas já pendentes continuam
válidas segundo as regras existentes; mudar a prioridade não revoga convites.
A ausência de ativação mantém o comportamento legado. Nenhum entrypoint de
produção foi ativado ou alterado.

## Validação executada

Python 3.12, fontes reais obtidas pelo conector GitHub em SHA fixo. Módulos
base conferidos por hash Git blob, sem dependências inventadas. Testes locais
com SQLite e dados fictícios; sem Google, Meta ou PostgreSQL real.

Executar dentro de `nexus_integrado`:

```sh
python3 -m unittest discover -s tests -p 'test_pilot_cascade_limits.py' -v
python3 -m unittest discover -s tests -p 'test_cascade.py' -q
python3 -m unittest discover -s tests -p 'test_cascade_outbox.py' -q
python3 -m unittest discover -s tests -p 'test_workflow.py' -q
```

Resultados: 8 novos métodos aprovados; 27 métodos existentes de cascade e
outbox aprovados; 40 de workflow aprovados. Total da seleção: **75/75**,
sem falhas, erros ou skips após o patch. Sintaxe dos módulos carregados válida.
Não foi executada a suíte global. As duas suítes cascade foram executadas
juntas por discovery sobre esses dois arquivos materializados; os comandos
acima também permitem repeti-las separadamente num checkout completo.

Cobertura nova: prioridade; preenchimento sem mover outras consultas;
reinício; worker antigo; isolamento por clínica; legado; recusa/expiração;
consentimento/compatibilidade; preservação de oferta pendente; flag inválida.
As datas e identificadores são fictícios. A confirmação resultante é LOCAL;
`google_written=False` e `messages_sent=0` permanecem explícitos.

## Próxima implementação — ainda pendente

1. Limitar a uma antecipação iniciada pelo NEXUS por consulta, com consumo
   durável, sem contar pedidos iniciados pelo paciente. Atenção: a tabela
   `cascade_offer_lineage` também inclui ofertas interativas preexistentes;
   não usar sua presença sozinha como prova de origem automática. Registrar
   origem explicitamente e definir tratamento conservador do legado.
2. Limitar a duas antecipações por cadeia, permitindo preencher a última vaga
   com pessoa sem consulta. `max_depth=2` sozinho NÃO prova esse requisito:
   profundidade inicial é zero e o motor legado não distingue o terceiro
   movimento de um preenchimento sem consulta. Revalidar no aceite, replay
   e reinício, incluindo menus compartilhados entre vagas/cadeias.
3. Compor o cenário sintético dos quatro papéis de paciente, mantendo pendente
   a distribuição dos quatro participantes humanos definida com o responsável.
4. Integrar a política ao coordenador externo somente após revisão dos
   contratos Calendar/PG da Skynet, garantindo escrita oficial confirmada
   antes de confirmação ao paciente. Este patch não realiza essa composição.

O laboratório PostgreSQL anterior não está disponível neste workspace;
os três testes reais solicitados à frente Morpheus continuam pendentes desta
rodada. Não usar Render como substituto nem equiparar SQLite a PostgreSQL.
Matriz #47 não promovida; E2E real continua sem comprovação nesta entrega.

## Continuidade

Rotina existente renovada para oito ciclos horários em 24/10/2026,
02h15–09h15 America/Sao_Paulo. Cada execução deve consultar HEAD, PR e
reservas atuais, implementar a próxima lacuna concreta e atualizar este
checkpoint com comandos, resultados e pendências. Não criar PR duplicado.
Prioridade à codificação, testes focados necessários. Não confundir agenda
horária com computação contínua. Sem merge, deploy, credenciais, contato
externo, dados reais ou novos custos nesta frente.
