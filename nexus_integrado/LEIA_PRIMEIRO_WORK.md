> **Atualização 20/10/2026 — Motor de cascata entregue:** 752 testes aprovados (231 históricos + 521 atuais). Consulte `README_CASCATA.md` e `RELATORIO_CASCATA_2026-10-20.md`. Os números abaixo representam etapas anteriores e foram mantidos como histórico. Nenhum Google Agenda ou WhatsApp foi conectado nesta nova etapa.

---

# Atualização — interface ligada à agenda local

**728 testes Python aprovados (231 históricos + 497 atuais).** JavaScript validado com `node --check`.

A interface em `scheduling_ui/` está ligada às rotas autenticadas da API. Oferece acesso com credencial temporária, escolha por dia ou horário, botões de opções, conferência antes do aceite, mensagem explícita de confirmação apenas local e saída que limpa a credencial. Não guarda credenciais em localStorage/sessionStorage. Scripts e estilos são arquivos separados; a política CSP não permite unsafe-inline.

Execute `python demo_agenda_duravel.py --directory ./dados_interface --serve` e abra `http://127.0.0.1:8767/` no mesmo computador. A credencial temporária aparece no terminal; use `paciente-demo` como referência fictícia. Não há endereço público nem acesso direto pelo celular nesta etapa.

Validação adicional concluída: JavaScript executado em DOM simulado (jsdom), conectado por HTTP à API real local e ao SQLite. Fluxo testado: acesso → preferência de horário → três datas → seleção → aceite → saída, sem armazenamento da credencial no navegador. **Isso não é uma validação visual em navegador real.** O Chromium não estava instalado e sua instalação falhou; responsividade visual e compatibilidade no Android permanecem pendentes de conferência.

Google Agenda e WhatsApp continuam sem conexão real. GitHub continua retornando zero repositórios acessíveis. Nenhuma publicação ou contratação foi feita. O layout não é apresentado como interface de produção concluída.

---
# Histórico das etapas anteriores

# Continuação Work — agenda durável e API local

## Resultado desta etapa

**726 testes aprovados: 231 históricos e 495 atuais.** Foram acrescentados 19 testes para persistência, concorrência, backup e API. O resultado reproduzível está em RESULTADO_WORK.txt.

- `durable_agenda.py` reutiliza as regras existentes do motor multiespecialidades dentro de transações SQLite. Ofertas, confirmações locais, cancelamentos, bloqueios externos e auditoria são preservados após reinício.
- Dois processos disputando a mesma vaga: somente um confirma. Falhas antes do commit revertem a operação inteira. Uma preferência nova invalida o menu anterior mesmo após reinício.
- Backup SQLite consistente e restauração testada, incluindo a proteção contra repetição de aceites.
- `scheduling_service.py` conecta as escolhas por dia/horário à agenda durável.
- `scheduling_server.py` oferece `/api/begin`, `/api/options` e `/api/click`, com credencial temporária e clínica derivada da autenticação. Perfil de visualização não pode reservar; parâmetros não podem trocar a clínica. Origem externa e opção não oferecida são rejeitadas.
- A API responde `local_confirmed`, `demo_only=true`, `google_written=false` e `messages_sent=0`. Uma confirmação local nunca é apresentada como gravação no Google.

## Executar

Na pasta do código, com Python 3.11+:

```bash
python run_tests.py
python demo_agenda_duravel.py --directory ./dados_teste_novos
python demo_agenda_duravel.py --directory ./dados_api --serve
```

A primeira demonstração percorre preferência, oferta, aceite após reabrir o banco, repetição idempotente e restauração do backup. Use uma pasta nova para repetir do início. O segundo comando mantém a API somente em `127.0.0.1:8767` e mostra uma credencial temporária no terminal; não compartilhe essa credencial. A API ainda não possui interface de paciente ou canal de mensagens conectado.

## Limites e implantação

Esta etapa conclui a persistência do fluxo LOCAL, não a implantação clínica. A fonte de disponibilidade do comando de demonstração é explicitamente fictícia. Não houve autenticação Google nem escrita em calendário externo. A integração real deve injetar leitura atualizada e exigir cobertura/frescor; o compromisso externo ainda exige protocolo de escrita e reconciliação.

O banco guarda uma fotografia completa por clínica para reaproveitar as regras existentes. Transações serializam operações; é adequado a piloto pequeno e precisa de avaliação de desempenho antes de produção. Os dicionários públicos só podem ser alterados dentro de `with agenda.lock:` ou pelos métodos da agenda. A API é para operador autenticado da clínica, não autenticação direta de pacientes. Credenciais e bancos não foram incluídos no ZIP.

Faltam interface final ligada à API, autenticação profissional/por paciente de produção, HTTPS, operação hospedada, monitoramento e canal oficial. Os dois motores históricos de escrita não foram fundidos; o fluxo durável usa o motor multiespecialidades e preserva o histórico v0.9.

Repositório recuperado do histórico: https://github.com/lucaspersonaljundiai-blip/nexus-agente . Nesta execução o conector listou zero repositórios; a consulta direcionada retornou GitHub 422, informando recurso inexistente ou sem permissão. Portanto, acesso e estado atual não foram confirmados, e nenhum push foi feito. A intenção antiga de executar pesquisas via GitHub Actions não constitui hospedagem confirmada do assistente clínico.

Nenhum serviço pago, mensagem externa ou alteração do NÁUTILOS.

---
## Registro da etapa anterior (mantido para rastreabilidade)

# Assistente NEXUS — integração Work, 20/10/2026

## Estado real

Piloto local consolidado. Não hospedado, não conectado a uma conta Google nesta execução e sem envio de WhatsApp. Não é uma implantação clínica concluída.

## Trabalho executado

- Recuperados o pacote Briefing Integrado e o motor histórico v0.9.
- Antes de mudanças: 231 testes históricos e 464 testes atuais passaram.
- Copiados 27 módulos/scripts/testes Python históricos sem alterar bytes. HISTORICAL_MANIFEST.json registra os hashes.
- Ponte `nexus_adaptacao/integrated_google.py`: reutiliza a autorização e a validação de calendário do v0.9 no leitor multiespecialidades. Recusa agenda principal e credencial com escopos diferentes do escopo exclusivo de leitura. Nenhuma autenticação externa foi executada.
- Persistência de ocupação de vagas explicitamente configuradas, com cobertura temporal, validade do snapshot, transação SQLite e isolamento por clínica. O adaptador exige o recorte COMPLETO de uma especialidade e profissional; não juntar fragmentos de profissionais chamando replace_snapshot separadamente.
- `preference_polls.py`: contrato de opções clicáveis para escolha por dia ou horário; consulta disponibilidade antes de perguntar preferência e revalida antes do aceite. Cliques antigos são invalidados quando a preferência muda. Menu do profissional disponível como contrato de dados.
- Briefing da API limitado exatamente a motivo, retorno e exames; identificação e data são obtidas separadamente no painel. Removidos nome da mensagem curta e modalidade do quadro de três informações no template offline.
- `check_integrated_google.py`: comando local para usar uma autorização de leitura já concedida. Não solicita nem imprime segredos.
- Suíte final: **707 testes aprovados (231 históricos + 476 atuais, incluindo 12 novos)**. Resultado em RESULTADO_WORK.txt.

## Reproduzir

Python 3.11 ou superior, a partir desta pasta:

```bash
python run_tests.py
python exportar_painel_offline.py
python check_integrated_google.py --help
```

As bibliotecas de requirements-google-v09.txt são necessárias somente para OAuth real, não para os testes offline. A autorização deve acontecer no ambiente do responsável por meio do fluxo Google; não enviar senha ou tokens pelo chat.

## Limites do merge

O código histórico foi preservado e sua autorização foi conectada ao leitor atual. Os dois motores de escrita simulada NÃO foram fundidos em uma única fonte transacional. Os botões de preferência têm lógica e testes, mas ainda precisam ser ligados a um canal real e à interface final. Os testes usam respostas Google e pacientes fictícios; não comprovam conexão externa.

O fluxo `SimulatedAgenda` continua em memória e sua confirmação significa apenas confirmação na simulação. O adaptador de ocupação não confirma consultas reais e não aplica sozinho todas as regras de elegibilidade, recursos e intervalos. O painel autenticado continua um protótipo local; não expor dados reais ou o servidor diretamente à internet.

## Pendências para concluir o produto

1. Acesso ao repositório privado nexus-agente: GitHub instalado, mas a consulta de repositórios acessíveis retornou uma lista vazia nesta sessão. Nenhum push realizado.
2. Definir ambiente de hospedagem e disponibilizar autorização OAuth da aplicação para agenda separada NEXUS — TESTES. O conector do ChatGPT não fornece credencial de servidor.
3. Consolidar agendamento durável em uma única transação e integrar a interface de escolhas ao atendimento; preservar os testes históricos como regressão.
4. Autenticação por clínica/profissional, controle por paciente, HTTPS, CSP, backup com restauração validada e monitoramento antes de exposição.
5. Canal oficial de mensagens, webhook verificado, consentimento e fila persistente. Não houve mensagens a terceiros nesta etapa.
6. Teste de ponta a ponta no ambiente hospedado com pacientes fictícios; autorização específica antes de gravações reais na agenda de teste, conforme diretrizes anteriores do projeto.

Nenhum serviço pago contratado. Nenhum compromisso real alterado. NÁUTILOS não foi modificado.

Os README antigos estão preservados como histórico; este arquivo descreve a execução atual.


## Continuar da etapa de integridade / retentativas

O novo pacote inclui `README_RELIABILITY.md`, `nexus_adaptacao/integrity.py`, `demo_guardrails.py` e testes para limites de retentativa, migração de esquema e bloqueio de confirmações com estado corrompido. O Work deve rodar `python run_tests.py` antes do merge, preservar todos os testes e usar `OutboxRetryPolicy` antes de conectar qualquer canal externo. A API `/api/integrity` só informa o estado LOCAL fictício; não confundir com sincronização real do Google. Não trabalhar simultaneamente com workers antigos no mesmo SQLite migrado.
