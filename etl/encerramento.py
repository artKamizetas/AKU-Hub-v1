"""
encerramento.py — Acompanha a saída de um colégio que deixou de ser atendido.

Marcar o colégio "Encerrando" (Configurações → Colégios e Crescimento) para a
produção e a reposição na hora; o que falta é esvaziar o estoque. Só com tudo
zerado o produto deve ser desativado no Bling — inativo some do Hub, e o saldo
que ainda estivesse na loja sumiria junto. Puro: sem streamlit nem Supabase.
"""

from etl import demanda


def resumo_encerramento(dados: dict, config: dict, colegio: str) -> dict:
    """
    {produtos_ativos, pecas_loja: {loja: peças}, pecas_cd, skus_negativos,
    pode_desativar}. Peças = só saldo positivo; o negativo é contado à parte
    porque compensaria peça que ainda existe e daria "zerado" falso.
    """
    detalhes = demanda.aplicar_alias_colegio(dados["detalhes"], config)
    do_colegio = set(detalhes.loc[detalhes["Marca_sku"].astype(str).str.strip() == colegio, "ID_produto"])
    ativos = do_colegio & set(dados["produtos"]["ID"])

    est = dados["estoque"][dados["estoque"]["ID_produto"].isin(ativos)]
    est = est.groupby(["ID_deposito", "ID_produto"], as_index=False)["saldoFisico"].sum()
    dep = est["ID_deposito"].astype(str).str.strip()
    cfg_dep = config["depositos"]

    def pecas(deposito_id):
        return int(est.loc[dep == str(deposito_id).strip(), "saldoFisico"].clip(lower=0).sum())

    nossos = [str(cfg_dep["central"]["deposito_id"]).strip()] + [
        str(l["deposito_id"]).strip() for l in cfg_dep["lojas"]]
    negativos = est[dep.isin(nossos) & (est["saldoFisico"] < 0)]["ID_produto"].nunique()
    lojas = {l["nome"]: pecas(l["deposito_id"]) for l in cfg_dep["lojas"]}
    cd = pecas(cfg_dep["central"]["deposito_id"])
    return {
        "produtos_ativos": len(ativos), "pecas_loja": lojas, "pecas_cd": cd,
        "skus_negativos": int(negativos),
        "pode_desativar": len(ativos) > 0 and sum(lojas.values()) + cd == 0 and negativos == 0,
    }
