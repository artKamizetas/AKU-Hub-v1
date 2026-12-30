"""
motor.py — O cálculo da premiação. Um só para a tela, a simulação e o fechamento.

PURO (só dicts). Recebe o resultado de cada pessoa (premiacao/contexto.py) e as regras
do plano (premiacao/planos.py) e devolve a linha da folha, com a conta de cada valor.
Cada parcela é arredondada em centavos ANTES de somar: a soma da folha é a soma do que
está escrito nela.
"""

from decimal import ROUND_HALF_UP, Decimal

from premiacao import planos


def centavos(v) -> float:
    """Arredonda como na calculadora (0,005 sobe); o round() do Python não faz isso."""
    return float(Decimal(repr(float(v or 0))).quantize(Decimal("0.01"), ROUND_HALF_UP))


def _br(v, casas=2) -> str:
    return f"{v:,.{casas}f}".replace(",", "x").replace(".", ",").replace("x", ".")


def _comissao(ctx: dict, bloco: dict) -> dict:
    tabela = bloco["tabela"]
    pct = (tabela.get(planos.TODOS) or tabela.get(ctx["cargo"]) or {}).get(ctx["nivel"])
    if pct is None:
        return {"rotulo": "Comissão", "conta": f"cargo {ctx['cargo'] or 'não informado'} fora do plano",
                "valor": 0.0}
    # Decimal desde a base: 0,37% de um valor em centavos tem casas que o float perde
    valor = Decimal(repr(ctx["venda"])) * Decimal(repr(float(pct))) / 100
    return {"rotulo": "Comissão", "valor": centavos(valor),
            "conta": f"{_br(pct)}% de R$ {_br(ctx['venda'])}"}


def _bonus(ctx: dict, bloco: dict) -> dict:
    cheio = float(bloco["valores"].get(ctx["nivel"]) or 0)
    nome = planos.NOMES_NIVEL[ctx["nivel"]]
    if not cheio:
        return {"rotulo": "Bônus", "conta": f"{nome}: sem bônus", "valor": 0.0}
    dias, total = ctx["dias"], ctx["dias_mes"]
    if bloco.get("proporcional", True) and total and dias < total:
        return {"rotulo": "Bônus", "valor": centavos(Decimal(repr(cheio)) * Decimal(repr(dias)) / Decimal(repr(total))),
                "conta": f"{nome}: R$ {_br(cheio)} × {_br(dias, 0)} de {_br(total, 0)} dias de loja"}
    return {"rotulo": "Bônus", "conta": nome, "valor": centavos(cheio)}


_BLOCOS = {planos.COMISSAO: _comissao, planos.BONUS_NIVEL: _bonus}


def apurar_pessoa(ctx: dict, regras: dict | None, ajustes: list = ()) -> dict:
    """`ctx` + {comissao, bonus, ajuste, total, memoria, sem_plano}."""
    memoria = [_BLOCOS[b["tipo"]](ctx, b) for b in (regras or {}).get("blocos", [])]
    memoria += [{"rotulo": "Ajuste", "conta": a["motivo"], "valor": centavos(a["valor"])} for a in ajustes]
    soma = {r: centavos(sum(m["valor"] for m in memoria if m["rotulo"] == r))
            for r in ("Comissão", "Bônus", "Ajuste")}
    return {**ctx, "sem_plano": not regras, "memoria": memoria,
            "comissao": soma["Comissão"], "bonus": soma["Bônus"], "ajuste": soma["Ajuste"],
            "total": centavos(sum(m["valor"] for m in memoria))}


def apurar(contextos: list, ativacoes: list, ajustes: list = ()) -> list:
    """
    A folha do mês. `ativacoes` = linhas de app.premio_ativacao; o plano de cada pessoa
    é o da unidade × função dela. Quem aparece em duas linhas recebe o ajuste só na primeira;
    quem não está na equipe (já saiu) ganha uma linha só com o ajuste.
    """
    planos_ = {(a["unidade"], a["funcao"]): a["regras"] for a in ativacoes}
    por_pessoa = {}
    for a in ajustes:
        por_pessoa.setdefault(str(a["vendedor_id"]), []).append(a)
    linhas = [apurar_pessoa(c, planos_.get((c["unidade"], c["funcao"])), por_pessoa.pop(c["vendedor_id"], []))
              for c in contextos]
    for vid, seus in por_pessoa.items():
        avulso = {"vendedor_id": vid, "nome": seus[0].get("nome") or vid, "funcao": planos.AVULSO, "unidade": "",
                  "cargo": "", "venda": 0.0, "metas": None, "nivel": "", "dias": 0.0, "dias_mes": 0.0,
                  "pedidos": [], "origem_meta": "", "inicio_suspeito": "", "fim_suspeito": "", "janela_cadastro": ""}
        linhas.append({**apurar_pessoa(avulso, None, seus), "sem_plano": False})
    return linhas


def total(linhas: list) -> float:
    return centavos(sum(l["total"] for l in linhas))
