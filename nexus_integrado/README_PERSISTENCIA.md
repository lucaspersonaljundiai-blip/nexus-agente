# Assistente NEXUS — Etapa de persistência e painel atualizável (protótipo LOCAL)

**Status verificado:** 344 testes automatizados aprovados (262 anteriores + 82 adicionais), com dados **100% fictícios** e sem conectar Google Agenda/WhatsApp. A aplicação original histórica 0.9 **ainda não foi integrada**.

## Novas funcionalidades

- `nexus_adaptacao/persistence.py`: persistência em SQLite sem dependências externas; evento operacional mínimo, com ID, clínica, especialidade, hora, tipo, referência pseudonimizada e valor facultativo.
- IDs de eventos únicos por clínica. Reenvio idêntico não duplica indicadores; divergência de conteúdo do mesmo ID levanta erro. Gravação de lotes em transação única com rollback se houver conflito.
- Fotografias de vagas atômicas e segmentadas por clínica e especialidade; recusa fotos antigas e detecta fotografias ausentes ou desatualizadas.
- `local_server.py`: servidor HTTP **somente leitura**, exclusivamente em `127.0.0.1`, com escopo fixo para uma clínica, sem endpoints de escrita. Proteção básica contra mudança de Host, CORS aberto ou dados de outra clínica via filtro.
- `painel_local_atualizavel.html`: painel que lê `/api/report`, atualiza automaticamente a cada 10 segundos e permite exportar CSV. Indicadores não contabilizam antecipação como consulta adicional.
- `demo_persistence.py`: popula o banco com eventos fictícios, permite acrescentar outro encaixe fictício e visualizar a atualização sem reiniciar o servidor.

## Como demonstrar no computador (Python 3.11+)

Na pasta `assistente_nexus_multiespecialidades`:

```bash
python -m unittest discover -s tests -q
python demo_persistence.py seed --db ./nexus_demo.sqlite
python local_server.py --db ./nexus_demo.sqlite --clinic horizonte --port 8765
```

No mesmo computador, abrir **http://127.0.0.1:8765/** no navegador. Em outro terminal, enquanto o servidor estiver aberto:

```bash
python demo_persistence.py append --db ./nexus_demo.sqlite
```

Em até 10 segundos o número de novos encaixes e o potencial bruto da especialidade Medicina aumentam no painel. Também é possível usar `--clinic movimento` para visualizar apenas a outra clínica fictícia **em outro processo/porta**, sem visualizar dados da Horizonte nesse processo. O exemplo inclui `nexus_exemplo_ficticio.sqlite`, pronto para testar, mas os comandos acima são os recomendados para criar uma base com horários atuais.

**Não use no celular diretamente:** o servidor exige Python e só abre no computador onde for executado; para acessar por celular ou outra rede será necessário acrescentar autenticação, HTTPS e hospedagem segura, tarefas ainda pendentes para o Work.

## Como interpretar os dados

- `new_bookings`: IDs de agendamentos novos únicos na clínica; não confundir com antecipações.
- `advances`: antecipações confirmadas, **sem** entrar na receita adicional.
- `potential_brl`: preço bruto atribuído a encaixes novos no protótipo; não significa dinheiro recebido ou lucro incremental.
- `free_slots`, `occupied_slots`, `blocked_slots`: amostras da última fotografia de vagas para **os próximos sete dias**, não vagas atuais do Google.
- `snapshot_stale`: true se a fotografia não existir ou for mais antiga do que 15 minutos; não oferecer vagas com base em fotografia stale.
- `demo_only: true` e `automated_sync_enabled: false` sinalizam que não é uma implantação real.

## Segurança e limites (essencial)

**Esse banco é para demonstração, não dados reais de pacientes.** Os IDs podem se tornar identificadores pessoais se vinculados a outra base; não inserir nomes, telefones, CPF, diagnóstico ou informações clínicas. Sem autenticação, isolamento por função, backup testado, retenção e exclusão LGPD, esse servidor **não pode ser exposto à internet ou usado em clínicas reais**. O painel local não escreve na agenda. A base de indicadores não é fonte de verdade para agendar: antes de qualquer alteração real, será necessário o mecanismo de reserva e confirmação transacional junto à API do calendário.

Para implantação, será preciso recuperar a v0.9 histórica, manter a suíte anterior, configurar OAuth da aplicação, integrar a sincronização em leitura e escrita com controles de versão, e construir autenticação/segregação robusta antes de usar informações reais. Ver `PROMPT_WORK_PROXIMA_ETAPA.md`.
