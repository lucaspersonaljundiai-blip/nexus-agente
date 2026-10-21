# Assistente NEXUS — Painel de controle (Demonstração offline)

**Novo nome do produto:** Assistente NEXUS para Clínicas de Atendimento Especializado. Não se limita à odontologia.

## Como abrir agora

Abra `painel_nexus_demo.html` em um navegador; ele é um arquivo independente, com todos os dados e scripts embutidos, e não precisa de internet nem servidor. O painel contém filtros por clínica, especialidade e últimos 7, 14 ou 30 dias. Também permite imprimir e exportar CSV. Os nomes das clínicas, vagas, eventos e valores são **100% fictícios**.

## O que os números significam

- **Encaixes novos:** novos agendamentos do NEXUS confirmados no cenário demonstrativo. Mesmo que um evento seja repetido com outro ID, cada `booking_ref` é contado uma vez por clínica.
- **Vagas recuperadas:** novos encaixes em vagas cuja origem registrada é cancelamento ou antecipação em cascata. Não inclui as antecipações por si só.
- **Antecipações:** agendamentos movidos para datas anteriores. **Não são consultas adicionais.**
- **Valor bruto potencial:** soma dos valores atribuídos **apenas a novos agendamentos** com preço informado. Não significa faturamento recebido, lucro, economia ou ganho incremental demonstrado versus operação real da clínica.
- **Ofertas preparadas:** rascunhos gerados pelo motor local; **não** significa mensagens efetivamente enviadas.
- **Horários livres:** contagens de amostras artificiais com estado livre no período — **não** são horários livres atuais do Google Agenda.
- **Clínicas, profissionais e especialidades:** sempre segmentar o acesso e os dados ao implantar. O exemplo agrupa 3 clínicas fictícias com seis especialidades.

## Como executar e testar

```bash
cd assistente_nexus_multiespecialidades
python -m unittest discover -s tests -q
python demo_painel.py
```

O `demo_painel.py` escreve `painel_nexus_demo.json` e `painel_nexus_demo.html` com cenários determinísticos. A biblioteca `nexus_adaptacao/dashboard.py` também possui o adaptador `from_simulated_agenda` que lê **somente os eventos da instância fictícia** `SimulatedAgenda` e gera indicadores pseudonimizados.

## Estrutura e limites atuais

Este pacote mantém o código e os testes anteriores (motor genérico, importação ICS, leitor Google simulado/somente leitura e conversas simuladas) e acrescenta cálculos de relatório, interface HTML e testes da camada de painel.

- **262 testes automatizados aprovados nesta etapa**, sendo 57 novos em relação aos 205 do pacote anterior. Esses números **não** incluem testes históricos do ZIP 0.9, pois seu código não foi integrado.
- O painel roda localmente. Não tem login, autenticação do paciente, banco de dados em produção, papéis por clínica, hospedagem, conexão operacional Google ou WhatsApp.
- Não introduzir dados sensíveis no HTML estático. Para operação real, o HTML deve consumir métricas agregadas de um backend autenticado, com regras de isolamento por clínica e LGPD; a entrega offline não serve para dados reais.
- Sem conexão permanente a Google/WhatsApp; nenhuma consulta real alterada e nenhum serviço pago contratado.
