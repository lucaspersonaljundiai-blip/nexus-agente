# Assistente NEXUS — Briefing integrado (protótipo local)

**Data:** 20/10/2026. **Ambiente:** demonstração com dados 100% fictícios.

## O que funciona nesta etapa

- O **mesmo banco SQLite de histórico** alimenta o briefing rápido e o painel de seis abas (`nexus_adaptacao/briefing_view.py`).
- Apresenta motivo da consulta, informação de retorno, existência e **nomes dos exames** relatados na consulta atual.
- Distingue a resposta **"Sim" sem nomes dos exames**, pedindo "Quais exames?", sem bloquear a reserva.
- Exibe histórico de consultas, contagens de cancelamentos e remarcações, exames, modalidade e observações.
- `briefing_demo_server.py`: API local autenticada (credencial de demonstração) para consultar o histórico e salvar **observações fictícias** no SQLite. Ao reler o briefing, a observação aparece em sua aba, sem entrar no resumo de WhatsApp.
- Isolamento por clínica nas consultas e nas notas; rejeita leitor sem papel autorizado. **A autenticação é apenas de demonstração**, não apropriada para dados reais.
- `exportar_painel_offline.py`: exporta um HTML interativo que pode ser aberto sem servidor, preenchido do mesmo banco fictício. **Anotações inseridas nesse HTML offline não são persistidas**.

## Como testar em computador (Python 3.11+)

Dentro da pasta `assistente_nexus_multiespecialidades`, execute:

```bash
python demo_briefing_integrado.py --db nexus_briefing_demo.sqlite --auth-db nexus_briefing_auth.sqlite
python briefing_demo_server.py --db nexus_briefing_demo.sqlite --auth-db nexus_briefing_auth.sqlite --port 8766
```

Abra `http://127.0.0.1:8766/` **no mesmo computador** e cole a credencial temporária exibida no primeiro comando. A credencial não aparece no HTML nem é salva no navegador. Se os bancos já existirem, use novos caminhos para um teste limpo.

Para testar a persistência, selecione Maria, abra **Observações**, digite uma anotação fictícia, salve, saia e entre novamente usando a mesma credencial. A nota deve estar presente. O servidor utiliza loopback (`127.0.0.1`), não fica acessível no celular pela rede.

Para abrir apenas o visual no celular, use `NEXUS_Painel_Integrado_Offline.html` fornecido em separado. É uma fotografia fictícia, sem gravação.

## Como executar os testes desta etapa

```bash
python -m unittest discover -s tests -p 'test_briefing*.py' -v
```

**Resultado confirmado nesta etapa:** 21 testes aprovados (11 de API e integração, 10 da visão de briefing). A suíte completa anterior foi tentada, mas não houve conclusão confiável nesta sessão. **Não afirmar que toda a suíte antiga passou nesta execução.**

## Limitações e próximos passos

- WhatsApp e Google Agenda ainda NÃO estão conectados. "WhatsApp" nesta etapa significa **prévia da mensagem**, não envio.
- O servidor está propositalmente preso ao computador local; não é um serviço autônomo nem seguro para expor na internet.
- Antes de dados reais: autenticação profissional com vínculo a cada médico e paciente, HTTPS, criptografia e backups do banco, autoria auditável das observações, isolamento mais granular, LGPD, consentimentos, retenção, gestão de segredos, CSP rígida, sessões seguras, testes de concorrência e integração com sistema de prontuário.
- Fazer auditoria e merge com v0.9 histórica antes de implantar em clínica.
- Quando o Google Agenda estiver integrado, revalidar horários antes de enviar o briefing; lembretes exigem consentimentos e verificação das regras da API oficial do WhatsApp.

Nenhum serviço pago foi ativado e nenhum dado ou agenda real foi alterado.
