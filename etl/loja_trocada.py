"""
loja_trocada.py — Vendas registradas na loja (ou com o vendedor) errada no Bling.

O pedido sai com nota e parcelas na loja em que foi digitado; trocar lá mexe no
fiscal. Aqui a correção é só de LEITURA do Daily: o admin confirma que a venda é
de outra loja e o Daily passa a mostrá-la na loja certa. O Bling não muda.

Regra do gestor (dez/2026): venda registrada errado APARECE no painel, mas NÃO
conta para a meta — nem da loja, nem do vendedor. `conta_na_meta` liga e desliga
isso sem perder as confirmações. Decisão em docs/decisoes.md (2026-12).

Guardado em app.parametros → daily.loja_trocada:
    {"conta_na_meta": False,
     "pedidos": {"<ID do pedido>": {"de": "Mossoró", "para": "Natal",
                                     "por": email, "em": ISO}}}
`para == de` = conferido, está certo (só some do aviso). Com `"vendedor_errado": <ID>`
a loja está certa e o NOME é que não: a venda conta para a loja e para nenhum
vendedor (não se sabe de quem é), qualquer que seja `conta_na_meta`. A decisão vale enquanto
o pedido seguir na loja `de` (e com aquele vendedor): se alguém corrigir no Bling, ela perde o efeito.

Módulo PURO: sem streamlit nem Supabase.
"""

import copy

import pandas as pd

from etl import metas

# Vendedores da mesma loja vendendo na outra no MESMO dia a partir dos quais
# parece a loja que foi trocada. Um só costuma ser o vendedor: em 2026 vários
# pedidos de Natal saíram com o nome do supervisor de Mossoró.
VENDEDORES_ERRO_PROVAVEL = 2

LEITURA_ERRO = "Erro provável"
LEITURA_CONFERIR = "Loja ou vendedor?"

# As três respostas da conferência.
LOJA_ERRADA, VENDEDOR_ERRADO, ESTA_CERTO = "loja", "vendedor", "certo"

ID_SEM_DONO = "SEM_DONO"
NOME_SEM_DONO = "Vendedor não identificado"


def _bloco(config: dict) -> dict:
    return ((config or {}).get("daily") or {}).get("loja_trocada") or {}


def conta_na_meta(config: dict) -> bool:
    """Venda corrigida conta para a meta? Padrão: NÃO."""
    return _bloco(config).get("conta_na_meta") is True


def decisoes(config: dict) -> dict:
    return _bloco(config).get("pedidos") or {}


def aplicar(pedidos: pd.DataFrame, config: dict) -> pd.DataFrame:
    """
    Aplica as decisões. Espera `ID`, `Loja ID` e `Vendedor` (ID); devolve cópia
    com `Loja ID` corrigido, `Vendedor` = ID_SEM_DONO se o nome estava errado, e:
      Loja Bling — nome da loja em que está registrado ("" fora do cadastro)
      Loja Trocada — confirmado como registrado na loja errada
      Fora da Meta — trocado E a regra manda não contar
      Vendedor Bling / Vendedor Errado — o ID registrado / confirmado errado
      Loja Conferida — já teve decisão (errado ou certo): sai do aviso
    """
    ped = pedidos.copy()
    lojas = config["depositos"]["lojas"]
    nome_do_id = {str(l["loja_id"]).strip(): l["nome"] for l in lojas}
    id_do_nome = {nome: i for i, nome in nome_do_id.items()}

    ped["Loja Bling"] = ped["Loja ID"].map(nome_do_id).fillna("")
    destino = pd.Series(pd.NA, index=ped.index, dtype="object")
    conferida = pd.Series(False, index=ped.index)
    ped["Vendedor Bling"] = ped["Vendedor"]
    vend_errado = pd.Series(False, index=ped.index)
    dec = decisoes(config)
    if dec:
        for idx in ped.index[ped["ID"].astype(str).isin(dec.keys())]:
            d = dec[str(ped.at[idx, "ID"])] or {}
            if d.get("de") != ped.at[idx, "Loja Bling"] or d.get("para") not in id_do_nome:
                continue
            if d.get("vendedor_errado") not in (None, str(ped.at[idx, "Vendedor"])):
                continue
            conferida.at[idx] = True
            vend_errado.at[idx] = d.get("vendedor_errado") is not None
            if d["para"] != d["de"]:
                destino.at[idx] = id_do_nome[d["para"]]
    trocada = destino.notna()
    ped["Loja ID"] = ped["Loja ID"].where(~trocada, destino)
    ped["Loja Trocada"] = trocada
    ped["Vendedor"] = ped["Vendedor"].where(~vend_errado, ID_SEM_DONO)
    ped["Vendedor Errado"] = vend_errado
    ped["Fora da Meta"] = trocada & (not conta_na_meta(config))
    ped["Loja Conferida"] = conferida
    return ped


def suspeitas(vendas: pd.DataFrame, config: dict, competencia: str) -> pd.DataFrame:
    """
    Vendas ainda não conferidas de vendedor atribuído a OUTRA loja, agrupadas por
    dia × loja registrada × loja do vendedor. `vendas` = linhas do df_detalhado
    (já nas situações de venda) da competência.
    """
    colunas = ["Data", "Registrada em", "Loja do vendedor", "Vendedores", "Pedidos",
               "Valor", "Leitura", "IDs", "IDs Vendedor"]
    atrib = metas.atribuicao_vendedores(config, competencia)
    casa = {vid: i.get("loja") for vid, i in atrib.items() if i.get("ativo", True)}
    v = vendas.assign(_casa=vendas["VendedorID"].map(casa))
    v = v[v["_casa"].notna() & (v["Loja Bling"] != "") & (v["_casa"] != v["Loja Bling"])
          & ~v["Loja Conferida"]]
    linhas = []
    for (dia, de, para), g in v.groupby([v["Data"].dt.normalize(), "Loja Bling", "_casa"]):
        nomes = sorted(g["Vendedor"].unique())
        por_id = g.drop_duplicates("ID_pedido").sort_values("ID_pedido")
        linhas.append({
            "Data": dia, "Registrada em": de, "Loja do vendedor": para,
            "Vendedores": ", ".join(n.split()[0] for n in nomes),
            "Pedidos": g["ID_pedido"].nunique(), "Valor": float(g["Valor"].sum()),
            "Leitura": LEITURA_ERRO if len(nomes) >= VENDEDORES_ERRO_PROVAVEL else LEITURA_CONFERIR,
            "IDs": por_id["ID_pedido"].astype(str).tolist(),
            "IDs Vendedor": por_id["VendedorID"].astype(str).tolist(),
        })
    df = pd.DataFrame(linhas, columns=colunas)
    return df.sort_values(["Leitura", "Data"], ascending=[True, False]).reset_index(drop=True)


# ---------------------------------------------------------------------
# Escrita: transformam o bloco gravado; não mutam o argumento
# ---------------------------------------------------------------------

def registrar(bloco: dict, grupos: list, decisao: str, usuario: str, quando: str) -> dict:
    """Grava a decisão (LOJA_ERRADA, VENDEDOR_ERRADO ou ESTA_CERTO) para os grupos
    de `suspeitas` (lista de dicts)."""
    if decisao not in (LOJA_ERRADA, VENDEDOR_ERRADO, ESTA_CERTO):
        raise ValueError(decisao)
    novo = copy.deepcopy(bloco or {})
    pedidos = novo.setdefault("pedidos", {})
    for g in grupos:
        de = g["Registrada em"]
        for pid, vid in zip(g["IDs"], g["IDs Vendedor"]):
            pedidos[str(pid)] = {
                "de": de, "para": g["Loja do vendedor"] if decisao == LOJA_ERRADA else de,
                "por": usuario, "em": quando,
                **({"vendedor_errado": str(vid)} if decisao == VENDEDOR_ERRADO else {})}
    return novo


def desfazer(bloco: dict, ids) -> dict:
    """Esquece a decisão desses pedidos: voltam a valer como estão no Bling."""
    novo = copy.deepcopy(bloco or {})
    ids = {str(i) for i in ids}
    novo["pedidos"] = {p: d for p, d in (novo.get("pedidos") or {}).items() if p not in ids}
    return novo


def definir_conta_na_meta(bloco: dict, conta: bool) -> dict:
    novo = copy.deepcopy(bloco or {})
    novo["conta_na_meta"] = bool(conta)
    return novo
