# Atendente virtual do estúdio no WhatsApp

Uma IA (Claude) que atende o WhatsApp oficial do estúdio. Ela:

- tira dúvidas sobre planos, preços, horários, endereço e método de treino;
- entende o objetivo da pessoa e registra quem quer começar (nome, objetivo, plano, período) e te avisa no WhatsApp, para você fazer o cadastro no **Next Fit**;
- orienta os alunos a agendar e remarcar as aulas pelo app Next Fit;
- passa a conversa para você quando pedem desconto, reclamam ou a pergunta foge do que ela sabe;
- pede a liberação médica antes de dizer se a pessoa pode treinar.

## O que você edita

**`estudio.yaml`**: preços, horários, textos e regras. A IA só fala o que estiver escrito ali. Itens entre `[colchetes]` ainda faltam, e a IA responde que vai confirmar com a equipe.

## Custos aproximados

| Item | Custo |
|---|---|
| Render (servidor, plano Starter + disco) | cerca de US$ 7–8 por mês |
| Chip pré-pago | cerca de R$ 15–20 por mês |
| Claude (API da Anthropic) | centavos por conversa |
| WhatsApp (Meta) | 1.000 respostas grátis por mês, depois cerca de R$ 0,035 cada |

## Passo a passo para colocar no ar (chip novo só para a Lara)

### 1. Chip
Compre um chip de qualquer operadora (pré-pago serve), ative e deixe num celular só para receber o SMS de confirmação. **Não instale o WhatsApp nesse número.**

### 2. Número na API oficial (Meta)
1. Em **business.facebook.com**, crie o portfólio de negócios do estúdio, se ainda não tiver.
2. Em **developers.facebook.com**, crie um app do tipo **Empresa** e adicione o produto **WhatsApp**.
3. Em *WhatsApp → Configuração da API*, adicione o número novo, com o nome "Studio Time Sanguino", e confirme pelo SMS.
4. Anote estes dados:
   - **Phone number ID** → `WHATSAPP_PHONE_NUMBER_ID`
   - **Token permanente**: em *Configurações do negócio → Usuários do sistema*, crie um usuário Admin, gere o token com as permissões `whatsapp_business_messaging` e `whatsapp_business_management` → `WHATSAPP_TOKEN`
   - **Chave secreta do app** (*Configurações do app → Básico*) → `WHATSAPP_APP_SECRET`
5. Cadastre uma forma de pagamento na conta do WhatsApp. Os primeiros 1.000 envios do mês são grátis.

### 3. Chave da IA
Em **console.anthropic.com**, crie a chave e coloque créditos → `ANTHROPIC_API_KEY`.

### 4. Render
1. Suba esta pasta para um repositório no GitHub.
2. No Render: **New → Blueprint**, escolha o repositório e preencha as variáveis. `PAINEL_SENHA` é uma senha à sua escolha.

### 5. Ligar o webhook
No app da Meta: *WhatsApp → Configuração → Webhook*
- URL: `https://SEU-SERVICO.onrender.com/webhook`
- Token de verificação: o `WHATSAPP_VERIFY_TOKEN` gerado no Render
- Assine o campo **messages**.

### 6. Divulgar
Troque o link do WhatsApp no Instagram e no Google para o número novo da Lara.

### Mais tarde: usar o seu número com o app (coexistência)
Precisa da 360dialog (a partir de € 49 por mês). Use `PROVEDOR=360dialog`, `D360_API_KEY` e `WEBHOOK_TOKEN`. O código já está pronto para isso.

## No dia a dia

- **Painel**: `https://SEU-SERVICO.onrender.com/painel`, com qualquer usuário e a `PAINEL_SENHA`. Mostra os interessados e quem pediu para falar com você.
- **Avisos no seu WhatsApp (99581-4886)**: a Lara te avisa de cada novo interessado. Pela regra do WhatsApp, o aviso só chega se você tiver mandado qualquer mensagem para o número da Lara nas últimas 24h. Mande um "bom dia" para ela toda manhã. Sem isso, os interessados ficam no painel.
- **Assumir uma conversa**: mande para o número da Lara `#pausar 5511XXXXXXXXX` (o número do cliente) e ela fica quieta com ele por 12h. Depois você chama o cliente do seu WhatsApp. Para devolver, mande `#voltar 5511XXXXXXXXX` ou use o botão no painel.

## Rodar os testes
```
pip install -r requirements.txt pytest pytest-asyncio
pytest
```
