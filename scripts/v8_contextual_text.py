"""Bounded Portuguese context for authenticated text intake; no provider authority."""
import re
import unicodedata

_PERIODS = {"manha", "tarde", "noite"}
_REPLIES = {"preference", "clarify", "question", "human", "resume"}
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def validate_context(value):
    if (type(value) is not dict or set(value) != {"period", "reply", "event_digest"}
            or (value["period"] is not None and value["period"] not in _PERIODS)
            or (value["reply"] is not None and value["reply"] not in _REPLIES)
            or type(value["event_digest"]) is not str
            or not _DIGEST.fullmatch(value["event_digest"])
            or (value["reply"] == "preference" and value["period"] is None)):
        raise ValueError("Invalid conversation context")
    return value


def classify_text(text, *, previous, event_digest, negation_v2=True):
    if type(text) is not str or len(text) > 4096:
        raise ValueError("Invalid free text")
    if previous is not None:
        validate_context(previous)
    period = previous["period"] if previous else None
    word = "".join(c for c in unicodedata.normalize("NFKD", text.casefold())
                   if not unicodedata.combining(c))
    word = " ".join(word.split())
    matches = set(re.findall(r"\b(manha|tarde|noite)\b", word))
    preference = re.search(r"\b(prefiro|preferencia|gosto|quero|posso|consigo|melhor|disponivel)\b", word)
    standalone = re.fullmatch(r"(?:de |a |pela |na )?(manha|tarde|noite)[.!]?", word)
    negated = re.search(r"\b(?:nao|nunca)\s+(?:\w+\s+){0,2}(?:prefiro|gosto|quero|posso|consigo)\b", word)
    if negation_v2 and not negated:
        negated = re.search(
            r"\b(?:prefiro|gosto|quero)\s+(?:de\s+)?(?:nao|nunca)\b[^,;.!?]*\b(?:manha|tarde|noite)\b",
            word,
        )
    if re.search(r"\b(atendente|humano|recepcionista|pessoa real)\b", word):
        reply = "human"
    elif (preference or standalone) and matches:
        if len(matches) == 1 and "?" not in word:
            mentioned_period = next(iter(matches))
            if negated:
                if negation_v2 and period == mentioned_period:
                    period = None
                reply = "clarify"
            else:
                period, reply = mentioned_period, "preference"
        else:
            reply = "clarify"
    elif "?" in word or re.search(r"\b(preco|valor|endereco|quanto custa|onde fica)\b", word):
        reply = "question"
    else:
        reply = "resume"
    return validate_context(dict(period=period, reply=reply, event_digest=event_digest))


def response_prefix(context):
    validate_context(context)
    reply = context["reply"]
    if reply == "preference":
        label = {"manha": "manhã", "tarde": "tarde", "noite": "noite"}[context["period"]]
        return "Claro! Anotei sua preferência pelo período da " + label + ". Vamos retomar a pergunta que ficou pendente."
    return {
        "clarify": "Só para entender melhor: você prefere manhã, tarde ou noite? Enquanto isso, esta pergunta continua pendente.",
        "question": "Recebi sua pergunta. Não tenho essa informação confirmada para responder com segurança. Podemos retomar a pergunta pendente?",
        "human": "Entendi que você quer falar com uma pessoa. Ainda não consigo encaminhar diretamente por aqui. Se quiser continuar comigo, esta pergunta está pendente.",
        "resume": "Recebi sua mensagem. Para não interpretar sua resposta de forma errada, vamos retomar esta pergunta.",
    }[reply]
