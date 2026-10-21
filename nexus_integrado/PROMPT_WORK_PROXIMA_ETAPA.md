# Continuação do Work — Assistente NEXUS

Você está implantando **Assistente NEXUS para Clínicas de Atendimento Especializado**, não um produto exclusivo para dentistas. Mantenha o NÁUTILOS fora deste trabalho. Não contrate serviços pagos nem envie WhatsApp ou altere compromissos pessoais.

## Arquivos para inspeção
- Este ZIP contém um protótipo Python local com **344 testes executados e aprovados**, incluindo persistência SQLite, painel local atualizado a cada 10 segundos, motores de conversa, agenda simulada, leitor ICS e leitor Google read-only simulado/preparado.
- O arquivo histórico `nexus_dentario_v09_google_somente_leitura.zip` está listado na Biblioteca em `/Projeto Nexus/`, mas não pôde ser extraído pelo chat. **Tente recuperá-lo pelo Work antes do merge.** Não diga que os 344 testes cobrem a versão histórica.
- `README_PERSISTENCIA.md` traz reprodução passo a passo. Execute novamente a suíte antes de modificar o código.

## Próximos passos
1. Abrir o ZIP, auditar a versão 0.9 histórica, mapear módulos e rodar sua suíte. Preservar comportamentos existentes.
2. Fazer merge incremental com este pacote e manter todos os testes aprovados; não recomeçar a aplicação do zero.
3. Criar uma aplicação com OAuth Google autorizada para a **agenda separada `NEXUS — TESTES`**. Em primeiro momento somente leitura, com tokens guardados fora de código/arquivo ZIP; testar fluxo de atualização de snapshots por eventos fictícios. O conector Google do ChatGPT não é credencial de servidor.
4. Acoplar a origem confiável de eventos operacionais ao SQLite, com versões, idempotência e trilha auditável, sem inserir informações clínicas sensíveis na camada de indicadores.
5. Tornar o painel realmente seguro antes de exposição: login, autorização por clínica/perfil, HTTPS, restrição de dados, backups, LGPD, CSP sem unsafe-inline e verificação de segurança. Não expor este servidor local como está.
6. Preparar escrita protegida na agenda de teste: verificação de disponibilidade imediatamente antes da confirmação, concorrência e bloqueio atômico, ETags/versionamento, proteção contra eventos recorrentes e falhas parciais. Solicitar autorização explícita do usuário antes de qualquer escrita real, mesmo na agenda de testes.
7. Somente depois: canal WhatsApp oficial com consentimento, webhook assinado, opt-out, fila de mensagens, custos transparentes e testes com pacientes fictícios.
8. Entregar relatório objetivo: funcionalidades realmente ligadas, testes executados, custos previstos, pendências e instruções de ativação.

**Não prometer operação autônoma 24h antes de haver hospedagem, processo recorrente e monitoramento funcionando.**
