# Ensaio do primeiro cadastro NEXUS

O teste alcança a revisão humana privada de um candidato fictício. A rota de identificação usa a cerimônia, a troca de estado, o verificador de assinatura, o armazenamento PostgreSQL e as verificações de prazo do NEXUS. A fixture do repositório assina tokens RS256 com uma chave de teste. O transporte fornece esses tokens em memória e confere o código, o estado e o desafio PKCE. A rede HTTP dos clientes usados pela aplicação fica bloqueada durante o ensaio.

## Reproduzir

Execute em Linux/WSL como usuário comum com PostgreSQL 18 instalado em `/usr/lib/postgresql/18/bin` e o ambiente virtual do NEXUS ativo. Informe o checkout com o primeiro cadastro local integrado.

```bash
python -B scripts/local_db/validate_isolated_ceremony.py --repo .
```

O runner cria um cluster PostgreSQL em diretório privado temporário, escolhe uma porta alta de loopback e configura autenticação SCRAM e TLS. O dono do cluster acessa apenas o socket Unix privado. Os dois papéis de teste acessam apenas o banco temporário. O runner usa cliente, chaves e assunto OIDC fictícios. Nenhuma configuração Google privada é necessária.

O papel de pareamento pode inserir o supervisor de teste e um desafio de cinco minutos. O runtime pode consumir códigos CSRF, criar o intento e registrar o candidato verificado. Os dois papéis carecem de privilégio de inserção em `bootstrap` e `principals`. O ensaio verifica a identidade do banco por nome, OID e proprietário antes de removê-lo. O cluster para antes da limpeza do diretório e das chaves voláteis.

## Resultados e limites

- A primeira tentativa de identificar sem autorização privada do pareamento retorna 403. O pareamento autorizado de teste prepara uma URL com escopo `openid`. A URL fica em memória.
- O callback de teste com assinatura e nonce válidos retorna 200 e grava um candidato criptografado, aguardando revisão humana.
- Nonce incorreto, assinatura alterada, cada replay e a revogação do INSERT de candidatos retornam 403. O único candidato continua registrado até o descarte do banco.
- O ensaio confirma zero sessões, principais, aprovações e registros de bootstrap. Comprova também o rollback de DDL interrompido em uma transação.
- A prova do processo HTTP/TLS real é separada: `GET /operator/enroll` usou um cliente privado carregado pelo servidor, com CA e hostname verificados e sem contato com provedores. O runner reproduzível usa somente credenciais de teste.

O consentimento da conta Google, a revisão e aprovação do primeiro operador, as políticas READ/WRITE, o serviço e a criação de evento continuam etapas operacionais independentes. O perfil real exigirá uma revisão separada das permissões de PostgreSQL e do acesso ao aprovador privado. Os GRANTs temporários deste ensaio cobrem apenas a chegada do candidato.
