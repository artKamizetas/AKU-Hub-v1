"""
ajuste_venda.py — Regras PURAS da correção de estoque de venda na loja errada.

Pedido de Natal digitado em Mossoró: o Bling baixou Mossoró, mas a peça saiu de
Natal. A correção é um AJUSTE: SAÍDA na loja certa + ENTRADA na loja em que foi
digitado. Vale sempre, conte ou não a venda para a meta. Vendedor errado não
entra aqui: a loja está certa, então o estoque também.
"""

import pandas as pd

from transferencias import regras

A_CORRIGIR, INCOMPLETO, CORRIGIDO = "A corrigir", "Lançamento incompleto", "Corrigido"
# Depois disso é provável que já tenha havido contagem: corrigir de novo erraria o saldo
DIAS_ALERTA_CONTAGEM = 30


def montar_itens(ids, itens: pd.DataFrame, pedidos: pd.DataFrame, catalogo: pd.DataFrame,
                 loja_registrada: str) -> list:
    """
    Itens dos pedidos `ids` somados por produto, no formato de `repositorio.criar`,
    mais `vende_la`: a loja registrada já vendeu o produto em OUTROS pedidos.
    """
    ids = {str(i) for i in ids}
    ped_item, prod = itens["ID_pedido"].astype(str), itens["ID_produto"].astype(str)
    da_loja = set(pedidos.loc[pedidos["Loja ID"].astype(str) == str(loja_registrada), "ID"].astype(str)) - ids
    vendidos_la = set(prod[ped_item.isin(da_loja)])
    alvo = ped_item.isin(ids)
    soma = itens.loc[alvo, "Quantidade"].groupby(prod[alvo]).sum()
    cat = catalogo.assign(_id=catalogo["id_produto_bling"].astype(str)).drop_duplicates("_id").set_index("_id")
    saida = []
    for idp, qtd in soma.items():
        if qtd <= 0:
            continue
        c = cat.loc[idp] if idp in cat.index else None      # inativo: vai pelo ID, que é o que o Bling usa
        sku = c["sku"] if c is not None else f"ID {idp}"
        saida.append({
            "id_produto_bling": idp, "sku": sku, "produto": c["produto"] if c is not None else "",
            "modelo": c["familia"] if c is not None else sku,
            "tamanho": c["tamanho_grade"] if c is not None else "",
            "colegio": c["colegio"] if c is not None else "",
            "origem_item": "MANUAL", "quantidade_sugerida": 0, "quantidade_pedida": int(qtd),
            "estoque_origem": None, "vende_la": idp in vendidos_la})
    return regras.ordenar(saida)


def conferencia(itens: list, saldos: dict, dep_certa: str, dep_registrada: str, contados: dict = None) -> pd.DataFrame:
    """
    A tabela da janela: saldo ao vivo das duas lojas, como fica, e se vem marcado.
    Vem DESMARCADO o produto que a loja registrada nunca vende e não está negativo
    lá: sem a correção ele deveria estar, então alguém pode já ter corrigido à mão.
    Idem o que foi contado depois da venda (`contados` = {produto: data}): o saldo já está certo.
    """
    linhas = []
    for i in itens:
        s, q = saldos.get(i["id_produto_bling"], {}), i["quantidade_pedida"]
        la, ca = int(s.get(str(dep_registrada), 0)), int(s.get(str(dep_certa), 0))
        contado = (contados or {}).get(str(i["id_produto_bling"]))
        duvida = contado is not None or (not i["vende_la"] and la >= 0)
        aviso = f"Contado em {contado:%d/%m}, depois da venda" if contado is not None else (
            "Pode já ter sido corrigido" if duvida else "")
        linhas.append({"id": i["id_produto_bling"], "corrigir": not duvida, "sku": i["sku"], "pecas": q, "la": la, "la_depois": la + q,
                       "ca": ca, "ca_depois": ca - q,
                       "aviso": aviso, "produto": i["produto"]})
    # Duvidosos no topo: são os que pedem decisão
    return pd.DataFrame(linhas).sort_values("corrigir", kind="stable").reset_index(drop=True)


def situacao(ajuste) -> str:
    """`ajuste` = transferência ligada ao pedido, ou None."""
    if not ajuste or ajuste["status"] == regras.CANCELADA:
        return A_CORRIGIR
    return CORRIGIDO if ajuste["status"] == regras.FINALIZADA else INCOMPLETO
