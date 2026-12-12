"""Configuração: variáveis de ambiente + arquivo estudio.yaml."""
import os
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parent.parent


def _env(nome: str, padrao: str = "") -> str:
    return os.environ.get(nome, padrao).strip()


# --- WhatsApp (Meta Cloud API) ---
WHATSAPP_TOKEN = _env("WHATSAPP_TOKEN")
WHATSAPP_PHONE_NUMBER_ID = _env("WHATSAPP_PHONE_NUMBER_ID")
WHATSAPP_VERIFY_TOKEN = _env("WHATSAPP_VERIFY_TOKEN")
WHATSAPP_APP_SECRET = _env("WHATSAPP_APP_SECRET")
GRAPH_VERSION = _env("GRAPH_VERSION", "v24.0")

# Provedor: "meta" (API direta) ou "360dialog" (necessário para coexistência
# com o app WhatsApp Business no mesmo número).
PROVEDOR = _env("PROVEDOR", "meta").lower()
D360_API_KEY = _env("D360_API_KEY")
# Segredo enviado num cabeçalho pelo provedor, para o webhook só aceitar chamadas dele.
WEBHOOK_TOKEN = _env("WEBHOOK_TOKEN")

# Número do dono (só dígitos, com 55 + DDD). Pode mandar comandos #pausar/#voltar.
DONO_WHATSAPP = "".join(c for c in _env("DONO_WHATSAPP") if c.isdigit())

# --- Claude ---
ANTHROPIC_API_KEY = _env("ANTHROPIC_API_KEY")
MODELO = _env("MODELO", "claude-sonnet-5-5")

# --- Controle de gastos da IA (US$) ---
PRECO_ENTRADA_MTOK = float(_env("PRECO_ENTRADA_MTOK", "2"))   # Sonnet 5.5
PRECO_SAIDA_MTOK = float(_env("PRECO_SAIDA_MTOK", "10"))
SALDO_INICIAL_USD = float(_env("SALDO_INICIAL_USD", "15"))
ALERTA_SALDO_USD = float(_env("ALERTA_SALDO_USD", "1"))

# --- Instagram ---
INSTAGRAM_TOKEN = _env("INSTAGRAM_TOKEN")
INSTAGRAM_ID = _env("INSTAGRAM_ID")
INSTAGRAM_USUARIO = _env("INSTAGRAM_USUARIO", "personal_lucas_sanguino")
INSTAGRAM_INTERVALO_MIN = int(_env("INSTAGRAM_INTERVALO_MIN", "10"))
INSTAGRAM_DIAS_COMENTARIOS = int(_env("INSTAGRAM_DIAS_COMENTARIOS", "2"))

# --- Outros ---
DB_PATH = _env("DB_PATH", str(RAIZ / "bot.db"))
PAINEL_SENHA = _env("PAINEL_SENHA")
ESTUDIO_YAML = Path(_env("ESTUDIO_YAML", str(RAIZ / "estudio.yaml")))
HISTORICO_MAX = int(_env("HISTORICO_MAX", "20"))


def carregar_estudio() -> dict:
    with open(ESTUDIO_YAML, encoding="utf-8") as f:
        return yaml.safe_load(f)


ESTUDIO = carregar_estudio()

# Contato ativo (faltas e cobrança). Desligado por padrão: nenhum envio sai
# enquanto CONTATO_ATIVO_ENVIO não for "1". Modelos de mensagem da Meta são
# obrigatórios fora da janela de 24h antes de ligar.
CONTATO_ATIVO_ENVIO = _env("CONTATO_ATIVO_ENVIO", "0") == "1"
COBRANCA_DIAS_APOS = tuple(int(x) for x in _env("COBRANCA_DIAS_APOS", "3,6").split(",") if x.strip())
