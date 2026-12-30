"""
planos.py — Regras de um plano de premiação: formato, validação e tabela da tela.

PURO (só dicts). O plano é uma lista de blocos; hoje existem dois:
    comissao      % sobre a venda do mês inteiro, por cargo × nível da meta
    bonus_nivel   R$ fixo por nível, proporcional aos dias de loja trabalhados
O supervisor não tem cargo: a tabela dele usa a chave TODOS.
"""

VENDEDOR, SUPERVISOR = "vendedor", "supervisor"
# AVULSO: só tem ajuste no mês (quem já saiu e ficou com diferença a pagar ou descontar)
AVULSO = "avulso"
FUNCOES = {VENDEDOR: "Vendedor", SUPERVISOR: "Supervisor", AVULSO: "Só ajuste"}

CARGOS = ("Júnior", "Pleno", "Sênior")
TODOS = "*"

# Níveis da meta como o plano os vê: abaixo da Prata também paga.
SEM_META = "nenhum"
NIVEIS = (SEM_META, "prata", "ouro", "diamante")
NOMES_NIVEL = {SEM_META: "Não meta", "prata": "Prata", "ouro": "Ouro", "diamante": "Diamante"}

COMISSAO, BONUS_NIVEL = "comissao", "bonus_nivel"
PCT_MAXIMO = 20.0          # acima disso é erro de digitação


def montar_supervisores(linhas: list, ultimo_dia: int) -> tuple:
    """
    Tabela da tela → (supervisores, erros). `linhas`: {"vendedor_id", "unidade", "inicio", "fim"},
    dias em branco = o mês todo. Dois na mesma loja só em períodos separados: senão a mesma venda
    pagaria os dois.
    """
    sups, erros = [], []
    for l in linhas:
        if not l.get("vendedor_id") and not l.get("unidade"):
            continue
        if not l.get("vendedor_id"):
            continue                                    # loja sem supervisor: vira aviso no fechamento
        if not l.get("unidade"):
            erros.append("Há um supervisor sem loja.")
            continue
        ini, fim = int(_numero(l.get("inicio")) or 1), int(_numero(l.get("fim")) or ultimo_dia)
        if not 1 <= ini <= fim <= ultimo_dia:
            erros.append(f"Dias inválidos para o supervisor de {l['unidade']}: de {ini} a {fim}.")
        if any(s["unidade"] == l["unidade"] and ini <= s["_f"] and s["_i"] <= fim for s in sups):
            erros.append(f"{l['unidade']} está com dois supervisores nos mesmos dias.")
        sups.append({"vendedor_id": str(l["vendedor_id"]), "unidade": l["unidade"], "_i": ini, "_f": fim,
                     **({"inicio": ini} if ini > 1 else {}), **({"fim": fim} if fim < ultimo_dia else {})})
    return [{k: v for k, v in s.items() if k[0] != "_"} for s in sups], erros


def cargos_do_plano(regras: dict) -> tuple:
    """Cargos com percentual cadastrado, na ordem de CARGOS."""
    tem = {c for b in (regras or {}).get("blocos", []) if b["tipo"] == COMISSAO for c in b["tabela"]}
    return tuple(c for c in CARGOS if c in tem)


def _numero(v):
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def montar(linhas: list, funcao: str, proporcional: bool = True) -> dict:
    """
    Tabela da tela → regras. `linhas`: uma por nível, {"nivel", "bonus", <cargo ou TODOS>: %}.
    Cargo inteiramente em branco fica fora do plano; bônus em branco = 0.
    """
    colunas = (TODOS,) if funcao == SUPERVISOR else CARGOS
    por_nivel = {l["nivel"]: l for l in linhas}
    tabela = {}
    for c in colunas:
        valores = {n: _numero((por_nivel.get(n) or {}).get(c)) for n in NIVEIS}
        if any(v is not None for v in valores.values()):
            tabela[c] = valores
    return {"funcao": funcao, "blocos": [
        {"tipo": COMISSAO, "tabela": tabela},
        {"tipo": BONUS_NIVEL, "proporcional": bool(proporcional),
         "valores": {n: _numero((por_nivel.get(n) or {}).get("bonus")) or 0.0 for n in NIVEIS}}]}


def desmontar(regras: dict, funcao: str) -> tuple:
    """Regras → (linhas da tela, proporcional). Sem regras: tabela em branco."""
    colunas = (TODOS,) if funcao == SUPERVISOR else CARGOS
    tabela, bonus, proporcional = {}, {}, True
    for b in (regras or {}).get("blocos", []):
        if b["tipo"] == COMISSAO:
            tabela = b["tabela"]
        elif b["tipo"] == BONUS_NIVEL:
            bonus, proporcional = b["valores"], b.get("proporcional", True)
    return [{"nivel": n, **{c: (tabela.get(c) or {}).get(n) for c in colunas}, "bonus": bonus.get(n)}
            for n in NIVEIS], proporcional


def validar(regras: dict, funcao: str) -> list:
    """Erros que impedem ativar ([] = pode)."""
    erros = []
    if (regras or {}).get("funcao") != funcao:
        erros.append("O plano é de outra função.")
    blocos = (regras or {}).get("blocos") or []
    tipos = [b.get("tipo") for b in blocos]
    if any(t not in (COMISSAO, BONUS_NIVEL) for t in tipos) or len(set(tipos)) != len(tipos):
        return erros + ["O plano tem um bloco desconhecido ou repetido."]
    tabela = next((b.get("tabela") or {} for b in blocos if b["tipo"] == COMISSAO), {})
    if not tabela:
        erros.append("Preencha os percentuais de comissão.")
    for cargo, valores in tabela.items():
        nome = "" if cargo == TODOS else f" de {cargo}"
        for n in NIVEIS:
            v = _numero(valores.get(n))
            if v is None:
                erros.append(f"Falta o percentual{nome} em {NOMES_NIVEL[n]}.")
            elif not 0 <= v <= PCT_MAXIMO:
                erros.append(f"Percentual{nome} em {NOMES_NIVEL[n]} fora de 0% a {PCT_MAXIMO:.0f}%.")
    for b in blocos:
        if b["tipo"] == BONUS_NIVEL:
            for n in NIVEIS:
                v = _numero((b.get("valores") or {}).get(n))
                if v is None or v < 0:
                    erros.append(f"Bônus inválido em {NOMES_NIVEL[n]}.")
    return erros
