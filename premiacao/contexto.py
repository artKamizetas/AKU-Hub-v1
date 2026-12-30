"""
contexto.py — O resultado de cada pessoa no mês, no formato que o motor consome.

PURO (pandas + dicts). Não recalcula venda nem meta: recorta o que `processar_daily`
já entrega. A venda da pessoa é a das LOJAS FÍSICAS (Encomendas e outros canais ficam
fora da meta e, por enquanto, sem plano: voltam em `sobras`, à vista).
"""

from datetime import date, timedelta

import pandas as pd

from etl import loja_trocada, metas
from etl.daily import sinais_de_janela
from premiacao import planos
from premiacao.motor import centavos

SEM_ATRIBUICAO = "Sem atribuição"


def _nivel(venda: float, metas_fat: dict | None) -> str:
    nome = metas.classificar_nivel(venda, metas_fat)["nivel"]
    return {v: k for k, v in planos.NOMES_NIVEL.items()}.get(nome, planos.SEM_META)


def _metas(linha) -> dict | None:
    m = {n: linha[f"Meta {planos.NOMES_NIVEL[n]}"] for n in planos.NIVEIS[1:]}
    return None if any(pd.isna(v) for v in m.values()) else {n: centavos(v) for n, v in m.items()}


def _pedidos(v: pd.DataFrame) -> list:
    return [[str(i), centavos(x)] for i, x in zip(v["ID_pedido"], v["Valor"])]


def _nome(v, vid: str) -> str:
    return v.strip() if isinstance(v, str) and v.strip() else f"Vendedor {vid}"


def vendas_do_mes(df_detalhado: pd.DataFrame, config: dict, competencia: str) -> pd.DataFrame:
    """As vendas efetivas do mês, inclusive as que não contam para a meta."""
    d = df_detalhado
    return d[(d["Data"].dt.strftime("%Y-%m") == competencia)
             & d["id_situacao"].isin(config["daily"]["situacoes_venda"])]


def valores_estranhos(vendas: pd.DataFrame) -> list:
    """Números dos pedidos sem peça ou com valor negativo: descontam de quem vendeu."""
    v = vendas[(vendas["Qtd Peças"] <= 0) | (vendas["Valor"] < 0)]
    return sorted(v["Pedido"].astype(str).unique())


def montar(df_detalhado, df_loja, df_vend, nomes: dict, config: dict, competencia: str,
           equipe: dict, hoje: date) -> tuple:
    """
    (contextos, sobras). `equipe` = {"cargos": {id: cargo}, "supervisores": [{vendedor_id,
    unidade, inicio, fim}]}; `nomes` = {id: nome} do Bling.

    Quem é supervisor no mês sai da lista de vendedores: a venda dele já entra na loja.
    `sobras` = venda que não paga vendedor nenhum: [{motivo, quem, pedidos, valor}]. Nada some calado.
    """
    ano, mes = int(competencia[:4]), int(competencia[5:7])
    ultimo = metas.dias_do_mes(competencia)
    todas = vendas_do_mes(df_detalhado, config, competencia)
    vendas = todas[~todas["Fora da Meta"]]              # loja errada, quando a regra manda não contar
    fisica = vendas[vendas["LojaConfig"] != ""]
    atrib = metas.atribuicao_vendedores(config, competencia)
    cals = {l["nome"]: metas.calendario_da_loja(config, l["nome"]) for l in config["depositos"]["lojas"]}
    cargos = (equipe or {}).get("cargos") or {}
    supervisores = (equipe or {}).get("supervisores") or []
    ids_sup = {str(s["vendedor_id"]) for s in supervisores}

    def _dias(loja, inicio, fim):
        return float(metas.dias_de_loja_no_mes(ano, mes, ultimo, [cals[loja]], inicio, fim)[1])

    contextos, sobras = [], []

    def _sobra(motivo, quem, v):
        if len(v):
            sobras.append({"motivo": motivo, "quem": quem, "pedidos": int(v["ID_pedido"].nunique()),
                           "valor": centavos(v["Valor"].sum())})

    for r in df_vend.to_dict("records"):
        vid = str(r["VendedorID"])
        v = fisica[fisica["VendedorID"] == vid]
        if vid in ids_sup:
            continue
        if r["Loja"] not in cals:
            _sobra("Fora da equipe do mês" if r["Loja"] == SEM_ATRIBUICAO else f"Loja {r['Loja']} fora do cadastro",
                   _nome(r["Vendedor"], vid), v)
            continue
        venda, m = centavos(v["Valor"].sum()), _metas(r)
        inicio, fim = int(r["Inicio Dia"]), int(r["Fim Dia"])
        ate = min(date(ano, mes, ultimo), hoje)
        abertos = [d for d in (date(ano, mes, 1) + timedelta(n) for n in range(ultimo))
                   if d <= ate and metas.loja_aberta(d, cals[r["Loja"]])]
        # Para saber se a pessoa trabalhou, vale até a venda que não conta para a meta
        dias_venda = todas.loc[todas["VendedorID"] == vid, "Data"].dt.date.tolist()
        sinal = sinais_de_janela(abertos, dias_venda, hoje, inicio > 1, fim < ultimo)
        contextos.append({
            "vendedor_id": vid, "nome": _nome(r["Vendedor"], vid), "funcao": planos.VENDEDOR, "unidade": r["Loja"],
            "cargo": cargos.get(vid) or r["Nivel Vendedor"] or "", "venda": venda, "metas": m,
            "nivel": _nivel(venda, m), "inicio": inicio, "fim": fim,
            "dias": _dias(r["Loja"], inicio, fim), "dias_mes": _dias(r["Loja"], 1, ultimo),
            "pedidos": _pedidos(v), "origem_meta": r["Origem Meta"],
            "inicio_suspeito": sinal["inicio_tardio"].isoformat() if sinal["inicio_tardio"] else "",
            "fim_suspeito": (sinal["parado_desde"].isoformat() if sinal["parado_desde"] else "sem vendas")
                            if sinal["parado"] else "", "janela_cadastro": ""})

    for s in supervisores:
        loja, vid = s["unidade"], str(s["vendedor_id"])
        if loja not in cals:
            continue
        r = df_loja[df_loja["Loja"] == loja].iloc[0]
        inicio, fim = int(s.get("inicio") or 1), min(int(s.get("fim") or ultimo), ultimo)
        v = fisica[(fisica["LojaConfig"] == loja) & fisica["Data"].dt.day.between(inicio, fim)]
        # O nível é o da LOJA no mês inteiro; a comissão, só do período em que ele a supervisionou
        cad = atrib.get(vid) or {}
        ini_c, fim_c = metas.janela_dias(cad, ultimo) if cad.get("ativo", True) else (1, ultimo)
        m, loja_toda = _metas(r), centavos(fisica.loc[fisica["LojaConfig"] == loja, "Valor"].sum())
        contextos.append({
            "vendedor_id": vid, "nome": _nome(nomes.get(vid), vid),
            "funcao": planos.SUPERVISOR, "unidade": loja, "cargo": "", "venda": centavos(v["Valor"].sum()),
            "metas": m, "nivel": _nivel(loja_toda, m), "inicio": inicio, "fim": fim,
            "dias": _dias(loja, inicio, fim), "dias_mes": _dias(loja, 1, ultimo),
            "pedidos": _pedidos(v), "origem_meta": r["Origem Meta"], "inicio_suspeito": "", "fim_suspeito": "",
            "janela_cadastro": f"dia {ini_c} ao {fim_c}" if ini_c > inicio or fim_c < fim else ""})

    _sobra("Vendedor não identificado", "", fisica[fisica["VendedorID"] == loja_trocada.ID_SEM_DONO])
    for quem, g in todas[todas["Fora da Meta"]].groupby("Vendedor"):
        _sobra("Registrada na loja errada, não conta para a meta", quem, g)
    for loja, g in vendas[vendas["LojaConfig"] == ""].groupby("Loja"):
        _sobra("Fora das lojas físicas", loja, g)
    ordem = {planos.VENDEDOR: 0, planos.SUPERVISOR: 1}
    lojas = [l["nome"] for l in config["depositos"]["lojas"]]
    contextos.sort(key=lambda c: (ordem[c["funcao"]], lojas.index(c["unidade"]), c["nome"]))
    return contextos, sobras
