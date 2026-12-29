"""
logistica.py — Reposição de Loja (orquestrador do Estoque-Alvo)

Para cada loja × SKU: quanto a loja deveria ter (Alvo), quanto o CD separa
agora (Separar), o que o CD não cobre (Falta) e o que pode voltar (Excesso).
As regras vivem em `etl/reposicao.py`; aqui só se costuram os DataFrames.

Giro é mantido como indicador informativo e NÃO entra na conta.
"""

import math
from datetime import timedelta

import pandas as pd

from etl import demanda, reposicao
from pedidos import grade

ACAO_CORRIGIR = "🚫 Corrigir estoque"
ACAO_SEM_CD = "🚨 Sem estoque no CD"
ACAO_PARCIAL = "⚠️ Repor parcial"
ACAO_REPOR = "✨ Repor"
ACAO_RECOLHER = "↩️ Recolher"
ACAO_OK = "✅ OK"

# Ordem da fila: o que exige ação primeiro
ORDEM_ACOES = [ACAO_CORRIGIR, ACAO_SEM_CD, ACAO_PARCIAL, ACAO_REPOR, ACAO_RECOLHER, ACAO_OK]

COLUNAS = [
    "Loja", "ID_produto", "SKU", "Produto", "Modelo", "Tamanho", "Colegio", "Categoria", "SuperCategoria",
    "Acao", "Separar", "Atados", "DesfazAtado", "Falta", "Excesso", "MotivoExcesso",
    "EstoqueLoja", "EmTransferencia", "EstoqueCentral", "Alvo", "AlvoIdeal", "Necessidade",
    "EmTransito", "ChegadaPrevista",
    "Fase", "JanelaDias", "DemandaJanela", "PA", "NivelServico", "Seguranca",
    "Participacao", "TaxaCresc", "DemandaAlta", "Gavetas", "LimitadoPorEspaco",
    "EmSortimento", "SortimentoOrigem", "GiroGlobal", "GiroLoja",
    "EstoquePrevisto", "NaoCoube", "Tipo", "ASair",
]


def _classificar(est_loja, est_central, separar, falta, excesso) -> str:
    if est_loja < 0 or est_central < 0:
        return ACAO_CORRIGIR
    if separar > 0:
        return ACAO_PARCIAL if falta > 0 else ACAO_REPOR
    if falta > 0:
        return ACAO_SEM_CD
    if excesso > 0:
        return ACAO_RECOLHER
    return ACAO_OK


def _motivo_excesso(excesso, em_sortimento: bool, alvo_ideal: int, horizonte: int,
                    colegio: str, encerrando: bool = False) -> str:
    if excesso <= 0:
        return ""
    if encerrando:
        return "Colégio encerrando"
    if not em_sortimento:
        return "Colégio fora do sortimento da loja" if colegio else "Sem colégio e sem venda na loja"
    if alvo_ideal == 0:
        return "Sem venda na rede (produto novo ou parado)"
    return f"Acima do que a loja vende numa alta inteira e em {horizonte} dias"


def _resumo_em_transito(em_transito) -> tuple:
    """(qtd por produto, 1ª chegada por produto) do que está para chegar ao CD."""
    if em_transito is None or len(em_transito) == 0:
        return {}, {}
    df = em_transito.copy()
    df["ID_produto"] = df["ID_produto"].astype(str).str.strip()
    qtd = df.groupby("ID_produto")["Quantidade"].sum().to_dict()
    chegada = {}
    if "DataPrevista" in df.columns:
        chegada = pd.to_datetime(df["DataPrevista"], errors="coerce").groupby(df["ID_produto"]).min().to_dict()
    return qtd, chegada


def _texto(valor) -> str:
    """Campo do cadastro como texto; vazio no espelho chega como NaN e viraria um colégio "nan"."""
    return "" if valor is None or pd.isna(valor) else str(valor).strip()


def _necessidade(linha: dict) -> int:
    """Peças até o alvo. Saldo negativo (loja ou CD) = sem sugestão até corrigir."""
    if linha["EstoqueLoja"] < 0 or linha["EstoqueCentral"] < 0:
        return 0
    return max(linha["Alvo"] - int(math.floor(linha["_est"])), 0)


def _excesso(linha: dict, reserva_tamanho: int) -> int:
    """Peças a recolher. Só fardamento: tênis e miudeza ficam na loja até vender."""
    if linha["Tipo"] != reposicao.FARDAMENTO:
        return 0
    # O que ainda está a caminho não se recolhe: acabou de ser mandado de propósito
    na_loja = linha["_est"] - linha["EmTransferencia"]
    return reposicao.excesso_loja(na_loja, linha["Alvo"], linha["_dem_horizonte"], linha["EmSortimento"],
                                  linha["_reserva_alta"], reserva_tamanho)


def processar_logistica(dados: dict, config: dict, em_transito: pd.DataFrame = None,
                        data_hoje=None, movimentos: tuple = None,
                        encher=False, cobertura_dias=None) -> pd.DataFrame:
    """
    Fila de reposição por loja × SKU (colunas em `COLUNAS`).

    `em_transito` (opcional): DataFrame [ID_produto, Quantidade, DataPrevista] do
    que já foi comprado e ainda não chegou ao CD. Sem ele as colunas
    `EmTransito`/`ChegadaPrevista` saem vazias — o resto da conta não depende dele.

    `movimentos` (opcional): `(saindo, chegando, a_sair)` de `transferencias.regras.movimentos`
    — o que já está em transferência e o estoque ainda não reflete. `EstoqueCentral`
    sai já DESCONTADO do reservado (é o que dá para mandar) e a loja conta o que está
    a caminho (`EmTransferencia`), senão a mesma peça seria sugerida duas vezes.

    `encher`: objetivo do lote. False = cobrir os próximos dias; True = além disso,
    lotar a vaga de quem tem gaveta com o que o CD tem, sem tirar o que a cobertura
    de nenhuma loja precisa (`reposicao.alvos_para_encher`). Produto só de arara e
    loja sem limite cadastrado seguem pela cobertura. Loja com capacidade em peças
    enche como uma gaveta só (`reposicao.encher_loja`). Aceita uma coleção de nomes
    para encher só essas lojas (o que sobra no CD é disputado entre as que enchem).
    Recolhimento só libera espaço quando o carro sai da loja: até lá as peças seguem
    ocupando lugar (`ASair`), embora já não sejam sugeridas de novo.
    `cobertura_dias`: troca, só nesta conta, a cobertura da fase (int = todas as lojas,
    {loja: dias} = cada uma a sua; loja de fora segue a fase).

    Só entram linhas que importam: SKU do sortimento da loja, ou com saldo na loja.
    """
    data_hoje = pd.Timestamp.now().normalize() if data_hoje is None else pd.Timestamp(data_hoje).normalize()
    params = reposicao.parametros(config)
    if cobertura_dias:
        params["cobertura_loja"] = (dict(cobertura_dias) if isinstance(cobertura_dias, dict)
                                    else {l["nome"]: int(cobertura_dias) for l in config["depositos"]["lojas"]})
    cfg_dep = config["depositos"]
    lojas_cfg = cfg_dep["lojas"]
    nomes_lojas = [l["nome"] for l in lojas_cfg]
    id_central = str(cfg_dep["central"]["deposito_id"]).strip()
    dias_giro = (config.get("logistica") or {}).get("dias_analise_giro", 30)
    exposicao = int(params["exposicao_minima"])
    meses_alta = {int(m) for m in (config.get("demanda") or {}).get("janela_alta", [12, 1, 2])}
    horizonte = int(params["recolher_horizonte_dias"])
    enche = set(nomes_lojas) if encher is True else set(encher or ())
    map_colegios = config.get("colegios") or {}

    produtos = dados["produtos"]
    itens = dados["itens"]
    detalhes = demanda.aplicar_alias_colegio(dados["detalhes"], config)

    # ---------------- Demanda da rede (motor do Simulador) ----------------
    dem = demanda.calcular_demanda_mensal_por_sku(
        dados, config, ativo_crescimento=bool(params["aplicar_crescimento"]))
    demanda_mes = {}                     # id_produto → {mês: demanda da rede}
    for idp, mes, q in zip(dem["ID_produto"], dem["Mes"], dem["DemandaMensalProjetada"]):
        demanda_mes.setdefault(idp, {})[int(mes)] = float(q)
    taxa_cresc = dem.drop_duplicates("ID_produto").set_index("ID_produto")["TaxaCrescimento"].to_dict()
    participacao, pa_sku = reposicao.participacao_por_loja(dados, config)

    # ---------------- Estoque e giro (informativo) ----------------
    est = dados["estoque"].groupby(["ID_produto", "ID_deposito"])["saldoFisico"].sum().to_dict()
    saindo, chegando, a_sair = (*(movimentos or ({}, {})), {})[:3]
    cd = {}                              # saldo que ainda dá para mandar; negativo fica à vista
    for idp in dados["estoque"]["ID_produto"].unique():
        saldo = est.get((idp, id_central), 0)
        cd[idp] = saldo if saldo < 0 else max(saldo - saindo.get((idp, id_central), 0), 0)
    mapa_pedido_loja = dados["pedidos"].set_index("ID")["Loja ID"].to_dict()
    recentes = itens[itens["Data"] >= data_hoje - timedelta(days=dias_giro)].copy()
    recentes["loja"] = recentes["ID_pedido"].map(mapa_pedido_loja)
    giro_global = recentes.groupby("ID_produto")["Quantidade"].sum().to_dict()
    giro_loja = recentes.groupby(["ID_produto", "loja"])["Quantidade"].sum().to_dict()

    # ---------------- Cadastro do produto ----------------
    det = detalhes.drop_duplicates("ID_produto", keep="last").set_index("ID_produto")[
        ["categoria", "Super_categoria", "Tamanho", "Marca_sku"]].to_dict("index")
    ids = [str(i).strip() for i in produtos["ID"]]
    skus = [str(s).strip() for s in produtos["codigo"]]
    nomes = list(produtos["Descricao"])
    onde = grade.identificar(skus, nomes, [det.get(i, {}).get("Tamanho", "") for i in ids])
    cadastro = {}
    for i, idp in enumerate(ids):
        d = det.get(idp, {})
        cadastro[idp] = {
            "sku": skus[i], "produto": nomes[i],
            "modelo": onde["linha"].iloc[i], "tamanho": onde["tamanho"].iloc[i],
            "colegio": _texto(d.get("Marca_sku")),
            "categoria": d.get("categoria", ""),
            "super_categoria": _texto(d.get("Super_categoria")),
        }
        cadastro[idp]["tipo"] = reposicao.tipo_do_produto(
            cadastro[idp]["colegio"], cadastro[idp]["super_categoria"], nomes[i])

    sortimento, origem = reposicao.sortimento_efetivo(
        params, nomes_lojas, reposicao.colegios_vendidos_por_loja(dados, config, data_hoje))
    fase = reposicao.fase_atual(config, data_hoje)
    transito_qtd, transito_chegada = _resumo_em_transito(em_transito)
    fracoes_horizonte = demanda.fracionar_janela_por_mes(data_hoje, data_hoje + timedelta(days=horizonte))

    altas = reposicao.venda_das_altas(dados, config, max(int(params["altas_na_sobra"]), 1))

    atado = int(params["pecas_por_atado"] or 0)
    # (loja, modelo) → limite por tamanho na arara · peças que a vaga guarda · peças livres nela
    arara_de, capacidade_de, folga_gaveta = {}, {}, {}

    # ---------------- 1ª passada: alvo por loja (com teto de espaço) ----------------
    linhas = {}                          # (loja, id_produto) → dict da linha
    for loja_cfg in lojas_cfg:
        nome = loja_cfg["nome"]
        id_loja = str(loja_cfg["loja_id"]).strip()
        id_dep = str(loja_cfg["deposito_id"]).strip()
        janela = reposicao.janela_protecao_dias(params, fase, nome)
        fracoes = demanda.fracionar_janela_por_mes(data_hoje, data_hoje + timedelta(days=janela))

        por_modelo = {}                  # modelo → {id_produto: alvo ideal}
        for idp in ids:
            c = cadastro[idp]
            est_loja = est.get((idp, id_dep), 0)
            meses_rede = demanda_mes.get(idp, {})
            vivo = sum(meses_rede.values()) > 0          # produto com demanda na rede
            fatia = participacao.get((idp, id_loja), 0.0)
            # Produto sem colégio (revenda, acessório) não cabe no cadastro por
            # colégio: fica onde a própria loja o vende.
            em_sortimento = (c["colegio"] in sortimento[nome]) if c["colegio"] else fatia > 0
            if not (em_sortimento and vivo) and est_loja == 0:
                continue                                  # nada a decidir nesta loja

            meses_loja = {m: q * fatia for m, q in meses_rede.items()}
            dem_janela = reposicao.demanda_da_janela(meses_loja, fracoes)
            pa = pa_sku.get(idp, 1.0)
            nivel = (map_colegios.get(c["colegio"]) or {}).get(
                "nivel_servico", params["nivel_servico_default"])
            seguranca = reposicao.seguranca_loja(dem_janela, pa, nivel)
            ideal = (reposicao.alvo_ideal(dem_janela, seguranca, exposicao)
                     if (em_sortimento and vivo) else 0)
            if ideal > 0:
                por_modelo.setdefault(c["modelo"], {})[idp] = ideal

            # Uma alta inteira com folga: a projetada ou a melhor das duas últimas, a maior
            venda_alta = max(sum(q for m, q in meses_loja.items() if m in meses_alta),
                             altas.get((idp, id_loja), 0.0))
            linhas[(nome, idp)] = {
                "Loja": nome, "ID_produto": idp, "SKU": c["sku"], "Produto": c["produto"], "Modelo": c["modelo"],
                "Tamanho": c["tamanho"], "Colegio": c["colegio"], "Categoria": c["categoria"],
                "SuperCategoria": c["super_categoria"],
                "Tipo": c["tipo"], "EstoqueLoja": est_loja, "EstoqueCentral": cd.get(idp, 0),
                "EmTransferencia": chegando.get((idp, id_dep), 0),
                # o que a loja terá quando as transferências em curso terminarem
                "_est": est_loja + chegando.get((idp, id_dep), 0) - saindo.get((idp, id_dep), 0),
                "ASair": a_sair.get((idp, id_dep), 0),     # reservadas, mas ainda na prateleira
                "AlvoIdeal": ideal, "Alvo": ideal,
                "EmTransito": transito_qtd.get(idp, float("nan")),
                "ChegadaPrevista": transito_chegada.get(idp, pd.NaT),
                "Fase": fase, "JanelaDias": janela, "DemandaJanela": round(dem_janela, 2),
                "PA": round(pa, 2), "NivelServico": nivel, "Seguranca": round(seguranca, 2),
                "Participacao": round(fatia, 4), "TaxaCresc": taxa_cresc.get(idp, 1.0),
                "DemandaAlta": round(sum(q for m, q in meses_loja.items() if m in meses_alta), 2),
                "Gavetas": 0.0, "LimitadoPorEspaco": False,
                "EmSortimento": em_sortimento, "SortimentoOrigem": origem[nome],
                "GiroGlobal": round(giro_global.get(idp, 0) / dias_giro, 2) if dias_giro > 0 else 0,
                "GiroLoja": round(giro_loja.get((idp, id_loja), 0) / dias_giro, 2) if dias_giro > 0 else 0,
                "_venda_diaria": dem_janela / janela,
                "_dem_horizonte": reposicao.demanda_da_janela(meses_loja, fracoes_horizonte),
                "_reserva_alta": venda_alta + reposicao.seguranca_loja(venda_alta, pa, nivel),
            }

        # Espaço: quem tem gaveta é o mapa da loja (confirmado, ou o sugerido pelo
        # perfil da alta); o alvo do dia só decide quanto vai dentro.
        n_gavetas = reposicao.gavetas_da_loja(params, nome)
        super_cat = {m: cadastro[next(iter(alvos))]["super_categoria"] for m, alvos in por_modelo.items()}
        farda = {m for m, alvos in por_modelo.items() if cadastro[next(iter(alvos))]["tipo"] == reposicao.FARDAMENTO}
        vaga = {m: reposicao.vaga_da_super_categoria(params, sc) for m, sc in super_cat.items()}
        com_gaveta = reposicao.mapa_confirmado(params, nome)
        if com_gaveta is None:
            venda_alta = {m: sum(linhas[(nome, i)]["DemandaAlta"] for i in alvos)
                          for m, alvos in por_modelo.items() if m in farda}
            com_gaveta = reposicao.sugerir_mapa(venda_alta, vaga, n_gavetas)
        for modelo, alvos in por_modelo.items():
            sc = super_cat[modelo]
            tem = n_gavetas is not None and modelo in com_gaveta and vaga[modelo] > 0
            # sem cadastro = sem teto; revenda não disputa arara nem gaveta
            if n_gavetas is None or modelo not in farda:
                finais = dict(alvos)
            else:
                finais = reposicao.aplicar_teto_espaco(
                    alvos, exposicao, reposicao.capacidade_da_vaga(params, sc) if tem else 0,
                    reposicao.arara_maxima(params, sc))
            for idp, alvo in finais.items():
                linha = linhas[(nome, idp)]
                linha["Alvo"] = alvo
                linha["Gavetas"] = vaga[modelo] if tem else 0.0
                linha["LimitadoPorEspaco"] = alvo < alvos[idp]
            onde_cabe = (nome, modelo)
            if n_gavetas is None or modelo not in farda:
                arara_de[onde_cabe], capacidade_de[onde_cabe] = 0, math.inf
            else:
                arara_de[onde_cabe] = reposicao.arara_maxima(params, sc)
                capacidade_de[onde_cabe] = reposicao.capacidade_da_vaga(params, sc) if tem else 0

    # Colégio marcado "tudo do CD": o alvo sobe até onde a loja não devolveria
    for (nome, _), linha in linhas.items():
        linha["_tudo"] = False
        if (linha["Colegio"] in params["mandar_tudo"].get(nome, ()) and linha["EmSortimento"]
                and linha["Tipo"] == reposicao.FARDAMENTO and linha["EstoqueLoja"] >= 0):
            piso = reposicao.piso_da_loja(linha["Alvo"], linha["_dem_horizonte"], linha["_reserva_alta"],
                                          params["reserva_tamanho"])
            vai = reposicao.tudo_do_cd(linha["_est"], linha["EstoqueCentral"], piso, atado)
            if vai > _necessidade(linha):
                linha["Alvo"], linha["_tudo"] = int(math.floor(linha["_est"])) + vai, True

    do_modelo = {}                       # (loja, modelo) → linhas
    for (nome, _), linha in linhas.items():
        do_modelo.setdefault((nome, linha["Modelo"]), []).append(linha)

    # ---------------- Loja com capacidade em peças: a cobertura tem de caber ----------------
    # Fardamento e tênis têm cada um o seu espaço; miudeza não tem limite.
    por_loja = {}                        # (loja, tipo) → {id_produto: linha}
    for (nome, idp), linha in linhas.items():
        linha["_max_envio"], linha["NaoCoube"] = math.inf, 0
        por_loja.setdefault((nome, linha["Tipo"]), {})[idp] = linha
    livre_loja = {}                      # (loja, tipo) → peças que ainda cabem depois do que já vai
    for espaco, da_loja in por_loja.items():
        nome, tipo = espaco
        teto = (reposicao.capacidade_da_loja(params, nome) if tipo == reposicao.FARDAMENTO
                else reposicao.capacidade_de_tenis(params, nome) if tipo == reposicao.TENIS else None)
        if teto is None:
            continue
        ocupado = sum(max(math.floor(l["_est"]), 0) + l["ASair"] for l in da_loja.values())
        livre = max(teto - ocupado, 0)
        # O que o CD não tem não ocupa lugar (e segue aparecendo como Falta no CD)
        envio = {i: min(_necessidade(l), max(int(l["EstoqueCentral"]), 0)) for i, l in da_loja.items()}
        cabe = {i: envio[i] for i, l in da_loja.items() if l["_tudo"]}          # vai inteiro; o resto divide a sobra
        cabe.update(reposicao.ratear_cd(
            {i: q for i, q in envio.items() if i not in cabe}, {i: l["_est"] for i, l in da_loja.items()},
            {i: l["_venda_diaria"] for i, l in da_loja.items()}, max(livre - sum(cabe.values()), 0)))
        for i, linha in da_loja.items():
            linha["_max_envio"] = cabe[i]
            linha["NaoCoube"] = envio[i] - cabe[i]
            if linha["NaoCoube"]:
                linha["Alvo"] -= linha["NaoCoube"]
                linha["LimitadoPorEspaco"] = True
        livre_loja[espaco] = max(livre - sum(cabe.values()), 0)

    if enche:
        # O que sobra no CD depois da cobertura de TODAS as lojas: encher uma não esvazia a outra
        livre_cd = {}
        for (_, idp), linha in linhas.items():
            livre_cd[idp] = livre_cd.get(idp, max(linha["EstoqueCentral"], 0)) - _necessidade(linha)
        for (nome, modelo), do_mod in do_modelo.items():
            vaga_cap = capacidade_de.get((nome, modelo), 0)
            if nome not in enche or not vaga_cap or math.isinf(vaga_cap):
                continue
            entram = {l["ID_produto"]: l for l in do_mod if l["AlvoIdeal"] > 0}
            fora = sum(max(l["_est"], 0) for l in do_mod if l["AlvoIdeal"] <= 0)   # ocupa lugar
            novos = reposicao.alvos_para_encher({
                idp: {"tera": (l["_est"] + min(_necessidade(l), max(l["EstoqueCentral"], 0))
                               if l["EstoqueLoja"] >= 0 else l["Alvo"]), "alvo": l["Alvo"],
                      "extra": max(int(livre_cd[idp]), 0) if l["EstoqueLoja"] >= 0 else 0,
                      "venda": min(l["DemandaAlta"], l["_dem_horizonte"])}
                for idp, l in entram.items()}, vaga_cap + exposicao * len(entram) - fora)
            for idp, alvo in novos.items():
                antes = _necessidade(entram[idp])
                entram[idp]["Alvo"] = alvo
                entram[idp]["LimitadoPorEspaco"] = alvo < entram[idp]["AlvoIdeal"]
                livre_cd[idp] -= _necessidade(entram[idp]) - antes

        for espaco in [e for e in livre_loja if e[0] in enche]:
            entram = {i: l for i, l in por_loja[espaco].items() if l["AlvoIdeal"] > 0 and l["EstoqueLoja"] >= 0}
            # Saldo negativo não recebe agora, mas o lugar do alvo fica guardado
            guardado = sum(l["Alvo"] for l in por_loja[espaco].values()
                           if l["AlvoIdeal"] > 0 and l["EstoqueLoja"] < 0)
            mais = reposicao.encher_loja({
                i: {"tera": l["_est"] + l["_max_envio"], "sai": l["_max_envio"],
                    "extra": max(int(livre_cd[i]), 0), "cd": l["EstoqueCentral"],
                    "venda": min(l["DemandaAlta"], l["_dem_horizonte"])}
                for i, l in entram.items()}, livre_loja[espaco] - guardado,
                atado if espaco[1] == reposicao.FARDAMENTO else 0)
            for i, n in mais.items():
                if n:
                    linha = entram[i]
                    linha["_max_envio"] += n
                    linha["Alvo"] = int(math.floor(linha["_est"])) + linha["_max_envio"]
                    linha["LimitadoPorEspaco"] = linha["Alvo"] < linha["AlvoIdeal"]
                    livre_cd[i] -= n
            livre_loja[espaco] -= sum(mais.values())

    # Espaço que sobra para arredondar ao atado: cada tamanho já reserva o seu
    # alvo, então fechar o atado de um nunca toma o lugar de outro que está em falta.
    for onde_cabe, capacidade in capacidade_de.items():
        no_fundo = sum(max(max(l["_est"], l["Alvo"]) - arara_de[onde_cabe], 0) for l in do_modelo[onde_cabe])
        folga_gaveta[onde_cabe] = max(capacidade - no_fundo, 0)

    # ---------------- 2ª passada: rateio do CD entre as lojas ----------------
    por_produto = {}
    for (nome, idp), linha in linhas.items():
        por_produto.setdefault(idp, []).append(nome)

    # Quem mais vende escolhe primeiro: é quem fica com a folga da gaveta.
    fila_atado = sorted(por_produto, key=lambda i: -sum(linhas[(n, i)]["_venda_diaria"] for n in por_produto[i]))
    for idp in fila_atado:
        lojas_do_sku = por_produto[idp]
        necessidades, estoques, vendas = {}, {}, {}
        for nome in lojas_do_sku:
            linha = linhas[(nome, idp)]
            linha["Necessidade"] = _necessidade(linha)
            necessidades[nome] = min(linha["Necessidade"], linha["_max_envio"])
            estoques[nome] = linha["_est"]
            vendas[nome] = linha["_venda_diaria"]
        saldo_cd = linhas[(lojas_do_sku[0], idp)]["EstoqueCentral"]
        separar = reposicao.ratear_cd(necessidades, estoques, vendas, saldo_cd)

        reservado, folga = {}, {}
        for nome in lojas_do_sku:
            linha = linhas[(nome, idp)]
            onde_cabe = (nome, linha["Modelo"])
            reservado[nome] = max(linha["_est"], linha["Alvo"], arara_de.get(onde_cabe, 0))
            # Nem além do espaço, nem além do que a loja vende: senão o próprio
            # arredondamento viraria "Recolher" amanhã.
            limite = min(reservado[nome] + folga_gaveta.get(onde_cabe, 0),
                         max(linha["Alvo"], math.ceil(max(linha["_dem_horizonte"], linha["_reserva_alta"]) - 1e-9)))
            folga[nome] = max(math.floor(limite - linha["_est"] - separar[nome]), 0)
            # A capacidade em peças é estimativa: por padrão não trava o arredondamento, senão o
            # lote que enche a loja sairia inteiro em atado quebrado (T-0010, 31 de 52 SKUs).
            espaco = (nome, linha["Tipo"])
            if espaco in livre_loja and not reposicao.fecha_atado_acima_do_limite(params, nome):
                folga[nome] = min(folga[nome], livre_loja[espaco])
        atado_sku = atado if linha["Tipo"] == reposicao.FARDAMENTO else 0       # só farda vem em atado
        saida = reposicao.separar_em_atados(separar, folga, saldo_cd, atado_sku)

        for nome in lojas_do_sku:
            linha = linhas[(nome, idp)]
            s = saida[nome]
            linha["Separar"] = s["qtd"]
            linha["Atados"] = (reposicao.descrever_atados(s["atados"], s["menor"], s["soltas"])
                               if atado_sku > 1 else "")
            linha["DesfazAtado"] = s["desfaz"]
            if s["qtd"] > separar[nome]:
                passou = linha["_est"] + s["qtd"] - reservado[nome]
                folga_gaveta[nome, linha["Modelo"]] -= max(passou, 0)
                linha["NaoCoube"] = max(linha["NaoCoube"] - (s["qtd"] - separar[nome]), 0)
                if (nome, linha["Tipo"]) in livre_loja:
                    livre_loja[nome, linha["Tipo"]] = max(livre_loja[nome, linha["Tipo"]] - (s["qtd"] - separar[nome]), 0)
            linha["Falta"] = max(linha["Necessidade"] - s["qtd"], 0)
            linha["Excesso"] = _excesso(linha, params["reserva_tamanho"])
            linha["MotivoExcesso"] = _motivo_excesso(
                linha["Excesso"], linha["EmSortimento"], linha["AlvoIdeal"], horizonte,
                linha["Colegio"], linha["Colegio"] in params["encerrando"])
            linha["EstoquePrevisto"] = linha["_est"]
            linha["Acao"] = _classificar(linha["EstoqueLoja"], linha["EstoqueCentral"],
                                         linha["Separar"], linha["Falta"], linha["Excesso"])

    df = pd.DataFrame(list(linhas.values()), columns=COLUNAS)
    if len(df) == 0:
        return df

    # Fila: ação mais urgente primeiro; dentro dela, o maior volume
    df["_ordem"] = df["Acao"].map({a: i for i, a in enumerate(ORDEM_ACOES)})
    df["_volume"] = df[["Separar", "Falta", "Excesso"]].max(axis=1)
    df = df.sort_values(["_ordem", "_volume", "Loja", "SKU"],
                        ascending=[True, False, True, True]).reset_index(drop=True)
    return df.drop(columns=["_ordem", "_volume"])


def lotacao(df: pd.DataFrame, params: dict, loja: str, tipo: str = reposicao.FARDAMENTO):
    """
    Ocupação da loja com capacidade em peças, no espaço de `tipo` (fardamento ou tênis) (a fila INTEIRA dela, sem filtro):
    {capacidade, hoje, a_sair, recolher, separar, depois, nao_coube}. None = loja sem o cadastro.
    `hoje` já conta o que está a caminho e AINDA conta o recolhimento que não saiu (`a_sair`).
    """
    capacidade = (reposicao.capacidade_da_loja if tipo == reposicao.FARDAMENTO
                  else reposicao.capacidade_de_tenis)(params, loja)
    if capacidade is None:
        return None
    x = df[(df["Loja"] == loja) & (df["Tipo"] == tipo)]
    a_sair, separar = int(x["ASair"].sum()), int(x["Separar"].sum())
    hoje = int(x["EstoquePrevisto"].clip(lower=0).sum()) + a_sair
    return {"capacidade": capacidade, "hoje": hoje, "a_sair": a_sair, "recolher": int(x["Excesso"].sum()),
            "separar": separar, "depois": hoje + separar, "nao_coube": int(x["NaoCoube"].sum())}


SIT_NEGATIVO = "Corrigir estoque"
SIT_SEM_CD = "Aguardando CD"
SIT_PARCIAL = "Separar + aguardando CD"
SIT_SEPARAR = "Separar hoje"
SIT_OK = "Abastecida"


def _situacao_gaveta(negativos, separar, falta) -> str:
    if separar > 0:
        return SIT_PARCIAL if falta > 0 else SIT_SEPARAR
    if falta > 0:
        return SIT_SEM_CD
    return SIT_NEGATIVO if negativos > 0 else SIT_OK


def modelos_encerrando(dados: dict, config: dict) -> set:
    """
    Modelos dos colégios "Encerrando". Vem do cadastro, não da fila: o modelo
    que já zerou nas lojas sai da fila e a gaveta dele ficaria presa no mapa.
    """
    encerrando = demanda.colegios_encerrando(config)
    if not encerrando:
        return set()
    det = demanda.aplicar_alias_colegio(dados["detalhes"], config).drop_duplicates(
        "ID_produto", keep="last").set_index("ID_produto")
    prod = dados["produtos"]
    prod = prod[prod["ID"].map(det["Marca_sku"]).astype(str).str.strip().isin(encerrando)]
    if prod.empty:
        return set()
    onde = grade.identificar([str(s).strip() for s in prod["codigo"]], list(prod["Descricao"]),
                             list(prod["ID"].map(det["Tamanho"]).fillna("")))
    return {str(m) for m in onde["linha"]}


def mapa_de_gavetas(df: pd.DataFrame, loja: str, params: dict,
                    fora: set = frozenset()) -> pd.DataFrame:
    """
    Os modelos de UMA loja e a gaveta de cada um, do que mais vende na alta para
    o que menos vende (a fila inteira da loja — filtro não muda gaveta).

    Colunas: Modelo, Produto, Colegio, SuperCategoria, Vaga ("Inteira"/"Meia"/
    "Só arara"), Vagas (gavetas que ocuparia: 1 / 0,5 / 0), TemGaveta, Sugerido
    (entraria pelo perfil da alta), DemandaAlta, Capacidade, NaGaveta (peças que
    estão HOJE além da arara, até a capacidade), Ocupacao (%), Separar, Falta,
    Situacao. Modelo do mapa confirmado que sumiu da fila continua listado: a
    gaveta é dele até alguém tirar — exceto os de `fora` (`modelos_encerrando`),
    cuja gaveta fica livre.
    """
    colunas = ["Modelo", "Produto", "Colegio", "SuperCategoria", "Vaga", "Vagas", "TemGaveta",
               "Sugerido", "DemandaAlta", "Capacidade", "NaGaveta", "Ocupacao", "Separar",
               "Falta", "Situacao"]
    exposicao = int(params["exposicao_minima"])
    confirmado = reposicao.mapa_confirmado(params, loja)
    linhas = []
    x = df[(df["Loja"] == loja) & (df["AlvoIdeal"] > 0) & (df["Tipo"] == reposicao.FARDAMENTO)]
    for modelo, g in x.groupby("Modelo", sort=False):
        sc = g["SuperCategoria"].iloc[0]
        vagas = reposicao.vaga_da_super_categoria(params, sc)
        capacidade = reposicao.capacidade_da_vaga(params, sc)
        fundo = int((g["EstoqueLoja"] - exposicao).clip(lower=0).sum())
        negativos = int((g["Acao"] == ACAO_CORRIGIR).sum())
        separar, falta = int(g["Separar"].sum()), int(g["Falta"].sum())
        linhas.append({
            "Modelo": str(modelo), "Produto": grade.produto_sem_variacao(g["Produto"].iloc[0]),
            "Colegio": g["Colegio"].iloc[0], "SuperCategoria": sc,
            "Vaga": {1.0: "Inteira", 0.5: "Meia"}.get(vagas, "Só arara"), "Vagas": vagas,
            "DemandaAlta": float(g["DemandaAlta"].sum()), "Capacidade": capacidade,
            "NaGaveta": min(fundo, capacidade),
            "Ocupacao": round(min(fundo, capacidade) / capacidade * 100) if capacidade else 0,
            "Separar": separar, "Falta": falta,
            "Situacao": _situacao_gaveta(negativos, separar, falta),
        })
    sugerido = reposicao.sugerir_mapa(
        {l["Modelo"]: l["DemandaAlta"] for l in linhas}, {l["Modelo"]: l["Vagas"] for l in linhas},
        reposicao.gavetas_da_loja(params, loja))
    com_gaveta = sugerido if confirmado is None else confirmado
    for l in linhas:
        l["Sugerido"] = l["Modelo"] in sugerido
        l["TemGaveta"] = l["Modelo"] in com_gaveta and l["Vagas"] > 0
    for modelo in sorted((confirmado or set()) - {l["Modelo"] for l in linhas} - set(fora)):
        resto = df[df["Modelo"] == modelo]            # ainda existe no cadastro?
        sc = resto["SuperCategoria"].iloc[0] if len(resto) else ""
        vagas = reposicao.vaga_da_super_categoria(params, sc)
        linhas.append({
            "Modelo": modelo, "Produto": "(sem alvo nesta loja)", "Colegio": "", "SuperCategoria": sc,
            "Vaga": {1.0: "Inteira", 0.5: "Meia"}.get(vagas, "Só arara"), "Vagas": vagas,
            "TemGaveta": vagas > 0, "Sugerido": False,
            "DemandaAlta": 0.0, "Capacidade": 0, "NaGaveta": 0, "Ocupacao": 0,
            "Separar": 0, "Falta": 0, "Situacao": "Sem venda prevista"})
    m = pd.DataFrame(linhas, columns=colunas)
    return m.sort_values(["DemandaAlta", "Modelo"], ascending=[False, True]).reset_index(drop=True)
