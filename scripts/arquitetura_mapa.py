#!/usr/bin/env python3
"""Ponte de mão dupla entre o mapa do NEXUS e o programa.

Fonte da verdade: docs/architecture/arquitetura.json.
  programa -> mapa : `check` compara o arquivo com o código real e falha se o mapa mente.
  mapa -> programa : `apply` aplica um pedido de mudança do mapa (JSON) no arquivo, depois de validar.

Somente arquivos locais. Não abre rede, não lê segredos, não envia mensagem e não muda
o comportamento do NEXUS: mudanças de comportamento seguem pelo fluxo normal de código e testes.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARQ = ROOT / "docs" / "architecture" / "arquitetura.json"
TIPOS = {"sun", "planet", "moon"}
OPS = {"set_estado", "set_orbita", "add_no", "add_ligacao", "remove_ligacao", "set_descricao"}
# Sinais no código que provam que uma integração está de fato ligada.
SINAIS = {"anthropic": [r"api\.anthropic\.com", r"ANTHROPIC_API_KEY"]}
ESTADOS_PLANEJADOS = {"planejada"}


def load(path=ARQ):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def dump(arq, path=ARQ):
    Path(path).write_text(json.dumps(arq, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def validar(arq):
    """Erros estruturais do arquivo de arquitetura (lista vazia = ok)."""
    erros, ids = [], [n["id"] for n in arq["nos"]]
    if len(ids) != len(set(ids)):
        erros.append("ids de nós repetidos")
    for n in arq["nos"]:
        if n["grupo"] not in arq["grupos"]:
            erros.append(f"{n['id']}: grupo desconhecido {n['grupo']}")
        if n["tipo"] not in TIPOS:
            erros.append(f"{n['id']}: tipo inválido {n['tipo']}")
        if n.get("orbita") and n["orbita"] not in ids:
            erros.append(f"{n['id']}: órbita aponta para nó inexistente {n['orbita']}")
        if n.get("orbita") == n["id"]:
            erros.append(f"{n['id']}: órbita em volta de si mesmo")
    for l in arq["ligacoes"]:
        for k in ("de", "para"):
            if l[k] not in ids:
                erros.append(f"ligação com nó inexistente: {l[k]}")
    if sum(1 for n in arq["nos"] if n["id"] == "nia") != 1:
        erros.append("a NIA precisa existir uma única vez, no centro")
    return erros


def check(arq, root=ROOT):
    """Compara o mapa com o código: o que o mapa diz estar ligado precisa estar no código, e vice-versa."""
    erros = validar(arq)
    codigo = ""
    for p in sorted(Path(root, "scripts").glob("*.py")) + sorted(Path(root, "src").rglob("*.py")):
        if p.name != Path(__file__).name:
            codigo += p.read_text(encoding="utf-8", errors="ignore") + "\n"
    for no_id, padroes in SINAIS.items():
        no = next((n for n in arq["nos"] if n["id"] == no_id), None)
        ligado = any(re.search(p, codigo) for p in padroes)
        if no is None and ligado:
            erros.append(f"o código usa {no_id}, mas o mapa não tem esse nó")
        elif no is not None and ligado and no["estado"] in ESTADOS_PLANEJADOS:
            erros.append(f"{no_id} está ligado no código, mas o mapa diz '{no['estado']}'")
        elif no is not None and not ligado and no["estado"] not in ESTADOS_PLANEJADOS:
            erros.append(f"o mapa diz que {no_id} está '{no['estado']}', mas o código não o usa")
    return erros


def apply(arq, pedido):
    """Aplica um pedido do mapa. Só estas operações são aceitas; qualquer outra é recusada."""
    arq = json.loads(json.dumps(arq))
    por_id = {n["id"]: n for n in arq["nos"]}
    for op in pedido.get("operacoes", []):
        t = op.get("op")
        if t not in OPS:
            raise ValueError(f"operação não permitida: {t}")
        if t == "set_estado":
            por_id[op["id"]]["estado"] = str(op["valor"])
        elif t == "set_descricao":
            por_id[op["id"]]["descricao"] = str(op["valor"])
        elif t == "set_orbita":
            por_id[op["id"]]["orbita"] = op["valor"] or None
        elif t == "add_no":
            n = {"id": op["id"], "rotulo": op["rotulo"], "grupo": op["grupo"], "tipo": op.get("tipo", "planet"),
                 "estado": op.get("estado", "planejada"), "desde": op.get("desde", 14),
                 "orbita": op.get("orbita"), "descricao": op.get("descricao", "")}
            arq["nos"].append(n)
            por_id[n["id"]] = n
        elif t == "add_ligacao":
            arq["ligacoes"].append({"de": op["de"], "para": op["para"], "relacao": op["relacao"]})
        elif t == "remove_ligacao":
            arq["ligacoes"] = [l for l in arq["ligacoes"] if not (l["de"] == op["de"] and l["para"] == op["para"])]
    erros = validar(arq)
    if erros:
        raise ValueError("pedido inválido: " + "; ".join(erros))
    return arq


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "check"
    arq = load()
    if cmd == "check":
        erros = check(arq)
        print("\n".join(erros) if erros else f"ok: {len(arq['nos'])} nós, {len(arq['ligacoes'])} ligações batem com o código")
        return 1 if erros else 0
    if cmd == "apply" and len(argv) > 2:
        dump(apply(arq, json.loads(Path(argv[2]).read_text(encoding="utf-8"))))
        print("aplicado")
        return 0
    print("uso: arquitetura_mapa.py check | apply pedido.json")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
