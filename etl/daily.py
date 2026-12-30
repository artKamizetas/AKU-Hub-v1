"""
daily.py — ETL Comercial / Acompanhamento de Metas Escalonadas

Gera a tabela detalhada de vendas e os resumos de meta (Prata/Ouro/Diamante,
por Faturamento e PA) por Loja e por Vendedor, para uma competência (mês)
dada. A regra de meta em si (classificação de nível, rateio vendedor←loja,
agregação) vive em etl/metas.py — este módulo só monta os DataFrames a
partir dos dados brutos. Modelo em docs/requisitos/metas-escalonadas.md.

Uso:
    from etl.daily import processar_daily
    detalhado, metas_loja, metas_vendedor = processar_daily(dados, config)
    # ou revisando um mês fechado:
    detalhado, metas_loja, metas_vendedor = processar_daily(dados, config, competencia="2026-03")
"""

import pandas as pd

from etl import demanda
from etl import loja_trocada
from etl import metas


# Pedidos criados no MESMO minuto a partir dos quais o lote é recarga do
# espelho, não venda: a loja nunca passou de 3 pedidos/minuto (dez/2025–dez/2026),
# e as recargas gravam dezenas a milhares no mesmo minuto (jan/2026: 625 pedidos
# em 27 minutos).
LOTE_RECARGA_POR_MINUTO = 4


# Peça de cima × peça de baixo, pela super categoria do cadastro: o pedido que
# leva as duas é um CONJUNTO. Vestido, maiô, sunga etc. não entram em nenhum
# lado. Sobrescrevível por daily.conjunto = {"cima": [...], "baixo": [...]}.
CONJUNTO_PADRAO = {
    "cima": ["Camiseta", "Polo", "Regata", "Moletom"],
    "baixo": ["Calça", "Calção", "Short-Saia", "Short", "Legging"],
}


def conjunto(config: dict) -> dict:
    cfg = ((config or {}).get("daily") or {}).get("conjunto") or {}
    return {lado: set(cfg.get(lado) or CONJUNTO_PADRAO[lado]) for lado in ("cima", "baixo")}


def indicadores_pa(vendas: pd.DataFrame, por: str = None) -> pd.DataFrame:
    """
    "PA na prática": de onde vem (ou não) a peça a mais. Por grupo (`por`) ou
    no total (por=None → uma linha, índice "Total"):
      Pedidos · PA · % 1 peça (pedidos de uma peça só) · % conjunto (levou
      peça de cima E de baixo) · % só cima · % só baixo.
    Espera as colunas do df_detalhado: ID_pedido, Qtd Peças, Tem Cima, Tem Baixo.
    """
    colunas = ["Pedidos", "PA", "% 1 peça", "% conjunto", "% só cima", "% só baixo"]
    if len(vendas) == 0:
        return pd.DataFrame(columns=colunas)
    v = vendas.drop_duplicates("ID_pedido")
    v = v.assign(
        _um=(v["Qtd Peças"] == 1).astype(float),
        _conj=(v["Tem Cima"] & v["Tem Baixo"]).astype(float),
        _cima=(v["Tem Cima"] & ~v["Tem Baixo"]).astype(float),
        _baixo=(v["Tem Baixo"] & ~v["Tem Cima"]).astype(float),
    )
    chave = v[por] if por else pd.Series("Total", index=v.index)
    g = v.groupby(chave)
    out = pd.DataFrame({
        "Pedidos": g["ID_pedido"].nunique(),
        "PA": g["Qtd Peças"].sum() / g["ID_pedido"].nunique(),
        "% 1 peça": g["_um"].mean() * 100,
        "% conjunto": g["_conj"].mean() * 100,
        "% só cima": g["_cima"].mean() * 100,
        "% só baixo": g["_baixo"].mean() * 100,
    })
    return out[colunas]


def hora_da_venda(data: pd.Series, criado: pd.Series) -> pd.Series:
    """
    Hora local da venda, ou NaT quando `Criado Em` não é a hora da venda.

    `pedidos.data` é só a data; `created_at` é gravado pelo webhook ~5 s depois
    do pedido, mas recargas do espelho o sobrescrevem. Vale quando (1) cai no
    mesmo dia de `Data` e (2) não faz parte de um lote (≥ LOTE_RECARGA_POR_MINUTO
    pedidos no mesmo minuto). Recebe TODOS os pedidos — o lote se mede no
    espelho inteiro, não na loja filtrada.
    """
    criado = pd.to_datetime(criado, errors="coerce")
    mesmo_dia = criado.dt.normalize() == pd.to_datetime(data, errors="coerce").dt.normalize()
    minuto = criado.dt.floor("min")
    em_lote = minuto.map(minuto.value_counts()).fillna(0) >= LOTE_RECARGA_POR_MINUTO
    return criado.where(mesmo_dia & ~em_lote)


def perfil_do_dia(vendas: pd.DataFrame, dia, desde=None, n: int = 8) -> tuple:
    """
    Que fração do dia sai em cada hora, nas `n` últimas vezes do MESMO dia da
    semana antes de `dia` (`desde` = início do horário atual da loja). Fração, não
    R$: em dezembro os sábados anteriores são da baixa e o valor enganaria.
    Retorna (perfil por hora, nº de dias usados); vazio com menos de 2 dias.
    """
    base = vendas[vendas["Hora Venda"].notna()]
    dias = base["Data"].dt.date
    anteriores = sorted({d for d in dias.unique()
                         if d.weekday() == dia.weekday() and d < dia
                         and (desde is None or d >= desde)}, reverse=True)[:n]
    vazio = pd.Series(dtype=float)
    if len(anteriores) < 2:      # 1 dia não é perfil — é um dia
        return vazio, 0
    base = base[dias.isin(anteriores)]
    ref = base.groupby(base["Hora Venda"].dt.hour)["Valor"].sum()
    return ((ref / ref.sum()) if ref.sum() > 0 else vazio), len(anteriores)


def fracao_do_dia(perfil: pd.Series, momento) -> float:
    """Quanto do dia típico já passou em `momento` (0 a 1)."""
    return float(perfil[perfil.index < momento.hour].sum()
                 + perfil.get(momento.hour, 0.0) * momento.minute / 60)


# Dias de loja FECHADOS sem venda a partir dos quais o card do vendedor
# pergunta pelo cadastro (início/fim). Um ou dois dias é folga normal.
DIAS_SEM_VENDA_ALERTA = 3


def sinais_de_janela(dias_de_loja, dias_com_venda, hoje, tem_inicio=False, tem_fim=False,
                     minimo: int = DIAS_SEM_VENDA_ALERTA) -> dict:
    """
    O que a venda diz sobre a janela de trabalho do vendedor no mês, quando o
    cadastro não diz (sem `inicio`/`fim` em `daily.vendedores_loja`).

    - `inicio_tardio`: data da 1ª venda, quando ela veio depois de `minimo`
      dias de loja fechados sem venda e o cadastro não tem início — a meta
      conta o mês inteiro e o vendedor parece atrasado sem estar.
    - `parado_desde`: última venda (None = nenhuma no mês) e `dias_parado`,
      quando já são `minimo`+ dias de loja fechados sem venda e o cadastro não
      tem fim — a projeção supõe que ele segue vendendo.

    `dias_de_loja`: os dias de loja do mês até hoje. Hoje não conta como dia
    sem venda: ainda está correndo.
    """
    fechados = sorted(d for d in dias_de_loja if d < hoje)
    vendas = sorted(set(dias_com_venda))
    inicio_tardio = None
    if not tem_inicio and vendas:
        if sum(1 for d in fechados if d < vendas[0]) >= minimo:
            inicio_tardio = vendas[0]
    parado_desde, dias_parado = None, 0
    if not tem_fim:
        ultima = vendas[-1] if vendas else None
        sem = [d for d in fechados if ultima is None or d > ultima]
        if len(sem) >= minimo and not (ultima is None and inicio_tardio):
            parado_desde, dias_parado = ultima, len(sem)
    return {"inicio_tardio": inicio_tardio, "parado": dias_parado > 0,
            "parado_desde": parado_desde, "dias_parado": dias_parado}


def _linha_resumo(vendido, pecas, pedidos, desconto, metas_fat, metas_pa,
                   dias_decorridos, dias_totais, origem) -> dict:
    """Colunas comuns a uma linha de Loja ou Vendedor: realizado + resumo de
    meta (faturamento e PA), delegando a classificação a etl/metas.py.
    Os dias são DIAS DE LOJA (metas.dias_de_loja_no_mes), não de calendário."""
    rf = metas.resumo_faturamento(vendido, metas_fat, dias_decorridos, dias_totais)
    rp = metas.resumo_pa(pecas, pedidos, metas_pa)
    ticket_medio = (vendido / pedidos) if pedidos > 0 else 0.0

    # Colunas de TEXTO saem como "" (nunca None): o pandas converteria None
    # para NaN numa coluna string, e a UI teria que distinguir os dois.
    # Os campos numéricos seguem None → NaN (célula vazia, comportamento certo).
    def _txt(v):
        return v if v else ""

    return {
        "Vendido": rf["vendido"],
        "Pecas": pecas,
        "Pedidos": pedidos,
        "Desconto": desconto,
        "Ticket Medio": ticket_medio,
        "Meta Prata": (metas_fat or {}).get("prata"),
        "Meta Ouro": (metas_fat or {}).get("ouro"),
        "Meta Diamante": (metas_fat or {}).get("diamante"),
        "Nivel": _txt(rf["nivel"]),
        "Proximo Nivel": _txt(rf["proximo_nivel"]),
        "Falta Proximo": rf["falta"],
        "Run Rate": rf["run_rate"],
        "Nivel Projetado": _txt(rf["nivel_projetado"]),
        "Ritmo Necessario": rf["ritmo_necessario"],
        "Dias Restantes": rf["dias_restantes"],
        # Média por dia de loja JÁ trabalhado (na janela do vendedor): o "hoje
        # faz R$ X/dia" que se compara com o "precisa R$ Y/dia".
        "Media Dia": (rf["vendido"] / dias_decorridos) if dias_decorridos and dias_decorridos > 0 else None,
        "PA": rp["pa"],
        "PA Meta Prata": (metas_pa or {}).get("prata"),
        "PA Meta Ouro": (metas_pa or {}).get("ouro"),
        "PA Meta Diamante": (metas_pa or {}).get("diamante"),
        "PA Nivel": _txt(rp["nivel"]),
        "PA Proximo Nivel": _txt(rp["proximo_nivel"]),
        "PA Falta Proximo": rp["falta"],
        "Origem Meta": origem,
    }


def _metas_dict(row_prefixo: str, row: dict) -> dict:
    """Reconstrói {prata,ouro,diamante} a partir das colunas 'Meta *'/'PA Meta *'
    de uma linha já montada — usado para agregar a linha TOTAL sem duplicar
    a leitura do config."""
    p, o, d = row[f"{row_prefixo} Prata"], row[f"{row_prefixo} Ouro"], row[f"{row_prefixo} Diamante"]
    if o is None:
        return None
    return {"prata": p, "ouro": o, "diamante": d}


def processar_daily(dados: dict, config: dict, competencia: str = None) -> tuple:
    """
    Processa vendas e calcula metas escalonadas.

    Args:
        competencia: "AAAA-MM" a revisar; None = mês corrente (default).

    Retorna:
        (df_detalhado, df_metas_loja, df_metas_vendedor)

        df_detalhado: cada pedido enriquecido com Vendedor, Loja, Situação, Colégio.
            Traz TODAS as vendas; quem compara com meta filtra `~Fora da Meta`
            (venda registrada na loja errada — etl/loja_trocada.py)
        df_metas_loja: resumo por loja (+ linha TOTAL) com metas Prata/Ouro/
            Diamante de Faturamento e PA, nível, falta, projeção
        df_metas_vendedor: idem por vendedor, com meta DERIVADA por rateio
            da loja a que está atribuído na competência (etl/metas.py)
    """
    cfg_daily = config["daily"]
    cfg_dep = config["depositos"]
    situacoes_venda = cfg_daily["situacoes_venda"]

    pedidos = dados["pedidos"]
    itens = dados["itens"]
    vendedores = dados["vendedores"]
    lojas = dados["lojas"]
    situacoes = dados["situacoes"]
    detalhes = demanda.aplicar_alias_colegio(dados["detalhes"], config)

    # ---------------------------------------------------------------
    # 1. Mapeamentos
    # ---------------------------------------------------------------
    map_vend = vendedores.set_index("ID")["nome"].to_dict()
    map_loja = lojas.set_index("ID")["descricao"].to_dict()
    map_sit = situacoes.set_index("ID")["descricao"].to_dict()

    # Mapa: loja_id da config → nome loja
    map_id_nome = {}
    for loja_cfg in cfg_dep["lojas"]:
        map_id_nome[str(loja_cfg["loja_id"]).strip()] = loja_cfg["nome"]

    # Mapa: ID_produto → Marca_sku (Colégio)
    map_colegio = detalhes.set_index("ID_produto")["Marca_sku"].to_dict()

    # ---------------------------------------------------------------
    # 2. Enriquecer Itens com dados do Pedido e Produto
    # ---------------------------------------------------------------
    # Venda registrada na loja errada (confirmada pelo admin) vai para a loja certa.
    ped = loja_trocada.aplicar(pedidos.drop_duplicates(subset=["ID"]), config)
    ped["NomeLoja"] = ped["Loja ID"].map(map_loja).fillna("Loja " + ped["Loja ID"])
    ped["NomeVendedorBling"] = ped["Vendedor Bling"].map(map_vend).fillna("Vend " + ped["Vendedor Bling"])
    map_vend[loja_trocada.ID_SEM_DONO] = loja_trocada.NOME_SEM_DONO
    ped["NomeVendedor"] = ped["Vendedor"].map(map_vend).fillna("Vend " + ped["Vendedor"])
    ped["Situacao"] = ped["id_situacao"].map(map_sit).fillna("Sit " + ped["id_situacao"].astype(str))
    ped["LojaConfig"] = ped["Loja ID"].map(map_id_nome).fillna("")
    ped["Hora Venda"] = (hora_da_venda(ped["Data"], ped["Criado Em"]) if "Criado Em" in ped.columns
                         else pd.Series(pd.NaT, index=ped.index, dtype="datetime64[ns]"))

    ped_cols = ped[["ID", "Data", "NomeLoja", "NomeVendedor", "Vendedor", "Cliente",
                     "Pedido", "Situacao", "id_situacao", "Loja ID", "LojaConfig", "Desconto",
                     "Hora Venda", "Loja Bling", "Loja Trocada", "Fora da Meta",
                     "Loja Conferida", "Vendedor Errado", "NomeVendedorBling"]].rename(
        columns={"ID": "ID_pedido", "Vendedor": "VendedorID", "NomeVendedorBling": "Vendedor Bling"})

    # Enriquecer itens com colégio
    itens_c = itens.copy()
    itens_c["Colegio"] = itens_c["ID_produto"].map(map_colegio).fillna("").astype(str)
    itens_c.loc[itens_c["Colegio"].isin(["", "nan"]), "Colegio"] = "Sem Colégio"
    if "Super_categoria" in detalhes.columns:
        _sc = itens_c["ID_produto"].map(detalhes.set_index("ID_produto")["Super_categoria"].to_dict())
    else:
        _sc = pd.Series("", index=itens_c.index)
    _lados = conjunto(config)
    itens_c["_cima"] = _sc.isin(_lados["cima"])
    itens_c["_baixo"] = _sc.isin(_lados["baixo"])

    # ---------------------------------------------------------------
    # 3. Agregar Itens por Pedido (peças reais + valor + desconto)
    # ---------------------------------------------------------------
    pecas_por_pedido = itens_c.groupby("ID_pedido")["Quantidade"].sum().to_dict()

    itens_c["_valor_bruto"] = itens_c["Quantidade"] * itens_c["Valor Unidade"]
    valor_bruto_por_pedido = itens_c.groupby("ID_pedido")["_valor_bruto"].sum().to_dict()

    desconto_por_pedido = itens_c.groupby("ID_pedido")["Desconto Item"].sum().to_dict()

    # Colégio dominante = o que tem mais peças no pedido
    colegio_por_pedido = (
        itens_c.groupby("ID_pedido")
        .apply(lambda g: g.loc[g["Quantidade"].idxmax(), "Colegio"] if len(g) > 0 else "Sem Colégio",
               include_groups=False)
        .reset_index()
    )
    colegio_por_pedido.columns = ["ID_pedido", "Colegio"]

    # Merge pedido com colégio, peças, valor e desconto
    df_detalhado = ped_cols.merge(colegio_por_pedido, on="ID_pedido", how="left")
    df_detalhado["Colegio"] = df_detalhado["Colegio"].fillna("Sem Colégio")
    df_detalhado["Qtd Peças"] = df_detalhado["ID_pedido"].map(pecas_por_pedido).fillna(0).astype(int)
    df_detalhado["Valor Bruto"] = df_detalhado["ID_pedido"].map(valor_bruto_por_pedido).fillna(0)
    _lado = itens_c.groupby("ID_pedido")[["_cima", "_baixo"]].any()
    df_detalhado["Tem Cima"] = df_detalhado["ID_pedido"].map(_lado["_cima"]).eq(True)
    df_detalhado["Tem Baixo"] = df_detalhado["ID_pedido"].map(_lado["_baixo"]).eq(True)

    # Desconto total = Desconto do Pedido + Soma de Descontos dos Itens
    desconto_itens = df_detalhado["ID_pedido"].map(desconto_por_pedido).fillna(0)
    df_detalhado["Desconto"] = pd.to_numeric(df_detalhado["Desconto"], errors="coerce").fillna(0) + desconto_itens

    # Valor = bruto - desconto total
    df_detalhado["Valor"] = df_detalhado["Valor Bruto"] - df_detalhado["Desconto"]

    df_detalhado = df_detalhado.rename(columns={
        "NomeLoja": "Loja",
        "NomeVendedor": "Vendedor",
    }).sort_values("Data", ascending=False).reset_index(drop=True)

    # ---------------------------------------------------------------
    # 4. Competência (mês de referência das metas — pode ser um mês fechado)
    # ---------------------------------------------------------------
    hoje = metas.agora_na_loja()
    competencia_atual = metas.chave_competencia(hoje.year, hoje.month)
    if competencia is None:
        competencia = competencia_atual
    ano_c, mes_c = int(competencia[:4]), int(competencia[5:7])
    dias_no_mes = pd.Timestamp(ano_c, mes_c, 1).days_in_month
    # Mês fechado (≠ mês corrente): já está completo, run rate = realizado.
    dia_atual = hoje.day if competencia == competencia_atual else dias_no_mes

    # Ritmo e projeção contam DIAS DE LOJA (sem domingo/feriado), cada loja
    # pelo seu calendário (feriado municipal). TOTAL = calendário da rede.
    calendarios = {l["nome"]: metas.calendario_da_loja(config, l["nome"]) for l in cfg_dep["lojas"]}

    def _dias(lojas, inicio=1, fim=None):
        return metas.dias_de_loja_no_mes(ano_c, mes_c, dia_atual,
                                         [calendarios[l] for l in lojas if l in calendarios],
                                         inicio=inicio, fim=fim)

    mask_mes = (df_detalhado["Data"].dt.month == mes_c) & (df_detalhado["Data"].dt.year == ano_c)
    mask_sit = df_detalhado["id_situacao"].isin(situacoes_venda)
    # Venda corrigida de loja pode não contar para a meta (regra do gestor):
    # sai de TODO número de meta e volta como "Fora Meta", à vista.
    vendas_todas = df_detalhado[mask_mes & mask_sit]
    vendas_mes = vendas_todas[~vendas_todas["Fora da Meta"]]
    _fora = vendas_todas[vendas_todas["Fora da Meta"]]
    fora_loja = _fora.groupby("Loja ID")["Valor"].sum().to_dict()
    fora_vend = _fora.groupby("VendedorID")["Valor"].sum().to_dict()

    # ---------------------------------------------------------------
    # 5. Metas por Loja (+ linha TOTAL)
    # ---------------------------------------------------------------
    linhas_loja = []
    for loja_cfg in cfg_dep["lojas"]:
        nome_loja = loja_cfg["nome"]
        id_loja = str(loja_cfg["loja_id"]).strip()
        vendas_loja = vendas_mes[vendas_mes["Loja ID"] == id_loja]

        vendido = float(vendas_loja["Valor"].sum())
        pecas = float(vendas_loja["Qtd Peças"].sum())
        desconto = float(vendas_loja["Desconto"].sum())
        n_pedidos = float(vendas_loja["ID_pedido"].nunique())

        m = metas.metas_da_loja(config, nome_loja, competencia)
        linha = {"Loja": nome_loja}
        linha.update(_linha_resumo(vendido, pecas, n_pedidos, desconto,
                                    m["faturamento"], m["pa"], *_dias([nome_loja]), m["origem"]))
        linha["Fora Meta"] = float(fora_loja.get(id_loja, 0.0))
        linhas_loja.append(linha)

    # Linha TOTAL: soma direta do realizado; meta agregada via etl/metas.py
    # (faturamento soma, PA pondera por pedidos — nunca a média simples)
    agg_fat = metas.agregar_faturamento([
        {"vendido": r["Vendido"], "metas": _metas_dict("Meta", r)} for r in linhas_loja
    ])
    agg_pa = metas.agregar_pa([
        {"pecas": r["Pecas"], "pedidos": r["Pedidos"], "metas": _metas_dict("PA Meta", r)} for r in linhas_loja
    ])
    total_desconto = sum(r["Desconto"] for r in linhas_loja)
    linha_total = {"Loja": "TOTAL"}
    linha_total.update(_linha_resumo(agg_fat["vendido"], agg_pa["pecas"], agg_pa["pedidos"], total_desconto,
                                      agg_fat["metas"], agg_pa["metas"], *_dias(list(calendarios)),
                                      "agregada"))
    linha_total["Fora Meta"] = sum(r["Fora Meta"] for r in linhas_loja)
    linhas_loja.append(linha_total)

    df_metas_loja = pd.DataFrame(linhas_loja)

    # ---------------------------------------------------------------
    # 6. Metas por Vendedor (meta DERIVADA por rateio da loja atribuída)
    # ---------------------------------------------------------------
    atrib = metas.atribuicao_vendedores(config, competencia)

    # Só loja física conta para a meta pessoal: Encomendas e outros canais têm visão à parte
    vendas_fis = vendas_mes[vendas_mes["LojaConfig"] != ""]
    if len(vendas_fis) > 0:
        grp = vendas_fis.groupby("VendedorID").agg(
            Vendido=("Valor", "sum"), Pecas=("Qtd Peças", "sum"),
            Desconto=("Desconto", "sum"), Pedidos=("ID_pedido", "nunique"),
        )
        realizado_vendedor = grp.to_dict("index")
    else:
        realizado_vendedor = {}

    vendedor_ids = set(realizado_vendedor.keys()) | set(fora_vend) | set(atrib.keys())
    vendedor_ids.discard(loja_trocada.ID_SEM_DONO)     # sem dono: só a loja conta
    linhas_vend = []
    for vid in sorted(vendedor_ids):
        dado = realizado_vendedor.get(vid, {"Vendido": 0.0, "Pecas": 0.0, "Desconto": 0.0, "Pedidos": 0.0})
        nome_v = map_vend.get(vid, f"Vend {vid}")
        info = atrib.get(vid)

        # Projeção e ritmo pela janela que o vendedor TRABALHA no mês: quem
        # entrou no dia 16 seria sempre "atrasado" medido contra o mês inteiro.
        # Venda é venda: o realizado é o do vendedor em qualquer loja; o
        # calendário é o da loja a que está atribuído.
        if info and info.get("ativo", True) and info.get("loja"):
            loja_v = info["loja"]
            m = metas.metas_do_vendedor(config, vid, loja_v, competencia)
            fat_m, pa_m, origem, peso_v = m["faturamento"], m["pa"], m["origem"], m["peso"]
            cota_v, nivel_v, definida_v = m["cota"], m["nivel"], m["definida"]
            dias_dec_v, dias_tot_v = _dias([loja_v], inicio=m["inicio"], fim=m["fim"])
            ini_v, fim_v = m["inicio"], m["fim"]
        else:
            loja_v, fat_m, pa_m, origem, peso_v = "Sem atribuição", None, None, "ausente", None
            cota_v, nivel_v, definida_v = None, "", False
            dias_dec_v, dias_tot_v = _dias(list(calendarios))
            ini_v, fim_v = None, None

        # Janela de dias no mês (dia de início e de fim; 1 e o último = sem
        # data cadastrada). O card usa para perguntar pelo cadastro.
        linha = {"VendedorID": vid, "Vendedor": nome_v, "Loja": loja_v, "Peso": peso_v,
                 "Nivel Vendedor": nivel_v, "Cota": cota_v, "Cota Definida": definida_v,
                 "Inicio Dia": ini_v, "Fim Dia": fim_v}
        linha.update(_linha_resumo(float(dado["Vendido"]), float(dado["Pecas"]), float(dado["Pedidos"]),
                                    float(dado["Desconto"]), fat_m, pa_m, dias_dec_v, dias_tot_v, origem))
        linha["Fora Meta"] = float(fora_vend.get(vid, 0.0))
        linhas_vend.append(linha)

    df_metas_vendedor = pd.DataFrame(linhas_vend)

    return df_detalhado, df_metas_loja, df_metas_vendedor
