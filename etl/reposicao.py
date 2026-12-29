"""
reposicao.py — Regras PURAS do Estoque-Alvo da loja (Reposição de Loja v2)

Um único número por loja × SKU, no lugar do antigo "VM + Pulmão":

    Demanda da loja    = demanda da rede (etl/demanda.py) × participação da loja no SKU
    Janela de proteção = cobertura da fase (alta | baixa) + prazo de entrega da loja
    Demanda da janela  = Σ demanda da loja nos dias [hoje, hoje + janela)
    Segurança          = Fator de Serviço × √(Demanda da janela × PA)
    Alvo ideal         = max(exposição mínima, ⌈Demanda da janela + Segurança⌉)
    Alvo               = Alvo ideal limitado pelo espaço (arara + vagas de gaveta do modelo)

Espaço (dez/2026) — duas decisões separadas:
  QUEM tem gaveta   = o mapa da loja: uma vaga por modelo, para quem mais vende na
                      ALTA (`sugerir_mapa`), valendo o ano todo depois de
                      confirmado (`mapa_gavetas`). Não olha CD nem calendário: a
                      gaveta é do modelo mesmo vazia.
  QUANTO vai dentro = o alvo do dia, até a capacidade da vaga.
A vaga é a gaveta inteira ou meia (`meia_gaveta`); super categoria em `so_arara`
(ex.: Moletom) não usa gaveta e tem limite próprio por tamanho. A arara guarda
`exposicao_minima` por tamanho e expande até `exposicao_maxima` só para o que a
gaveta não cobriu.
"""

import math

import pandas as pd

from etl import demanda
from etl.config_edicao import DIAS_SEMANA

FASE_ALTA = "alta"
FASE_BAIXA = "baixa"

FARDAMENTO, TENIS, MIUDEZA = "Fardamento", "Tênis", "Miudeza"

ORIGEM_CADASTRO = "cadastro"
ORIGEM_VENDAS = "vendas"

CAPACIDADE_PADRAO = "_padrao"

DEFAULTS = {
    "exposicao_minima": 2,
    "exposicao_maxima": 3,
    "cobertura_dias_alta": 3,
    "cobertura_dias_baixa": 15,
    "nivel_servico_default": 95,
    "aplicar_crescimento": True,
    "recolher_horizonte_dias": 120,
    "pecas_por_atado": 5,
    "reserva_tamanho": 1,        # o recolhimento nunca deixa menos que isto de um tamanho
    "altas_na_sobra": 2,         # a sobra olha a melhor destas últimas altas
}

VAGA_INTEIRA = 1.0
MEIA_VAGA = 0.5

# Sortimento derivado das vendas: o colégio só conta se a loja vendeu ao menos
# isto em 12 meses (mesmo gate de volume do crescimento observado). Sem ele,
# uma peça avulsa de um colégio de outra cidade traria a grade inteira.
MIN_PECAS_SORTIMENTO = 30

# Chaves que já existiam no bloco `vm` e podem estar gravadas em app.parametros:
# valem enquanto a seção nova não for salva pela primeira vez.
_LEGADO_VM = ("nivel_servico_default", "aplicar_crescimento")


def parametros(config: dict) -> dict:
    """
    Parâmetros efetivos da reposição: `config["reposicao"]` → legado `config["vm"]`
    (só nível de serviço e toggle de crescimento) → DEFAULTS. Devolve também
    `lojas`, `capacidade_gaveta` e `sortimento` já como dicts (nunca None).
    """
    rep = config.get("reposicao") or {}
    vm = config.get("vm") or {}
    out = {}
    for chave, padrao in DEFAULTS.items():
        if rep.get(chave) is not None:
            out[chave] = rep[chave]
        elif chave in _LEGADO_VM and vm.get(chave) is not None:
            out[chave] = vm[chave]
        else:
            out[chave] = padrao
    # A arara nunca expande para MENOS que a exposição mínima.
    out["exposicao_maxima"] = max(int(out["exposicao_maxima"]), int(out["exposicao_minima"]))
    out["lojas"] = rep.get("lojas") or {}
    out["capacidade_gaveta"] = rep.get("capacidade_gaveta") or {}
    out["meia_gaveta"] = sorted({str(s).strip() for s in (rep.get("meia_gaveta") or []) if str(s).strip()})
    out["so_arara"] = {str(s).strip(): max(int(v), 1)
                       for s, v in (rep.get("so_arara") or {}).items() if str(s).strip() and v}
    out["mapa_gavetas"] = rep.get("mapa_gavetas") or {}
    out["sortimento"] = rep.get("sortimento") or {}
    out["mandar_tudo"] = {str(l): {str(c).strip() for c in (cs or [])} for l, cs in (rep.get("mandar_tudo") or {}).items()}
    out["encerrando"] = demanda.colegios_encerrando(config)
    return out


def fase_atual(config: dict, data_hoje) -> str:
    """Alta se o mês de hoje está em `demanda.janela_alta` (a mesma do Simulador)."""
    janela = (config.get("demanda", {}) or {}).get("janela_alta", [12, 1, 2])
    return FASE_ALTA if pd.Timestamp(data_hoje).month in {int(m) for m in janela} else FASE_BAIXA


def cobertura_da_fase(params: dict, fase: str) -> int:
    return int(params["cobertura_dias_alta" if fase == FASE_ALTA else "cobertura_dias_baixa"])


# =================================================================
# CALENDÁRIO DE ENVIOS — em que dias sai carga e a partir de quantas peças
# =================================================================
def dias_de_envio(params: dict, fase: str, nome_loja: str) -> list:
    """Dias da semana (0 = segunda) em que sai carga para a loja; [] = sem calendário."""
    nomes = (params["lojas"].get(nome_loja) or {}).get(f"envio_{fase}") or []
    return sorted(DIAS_SEMANA.index(d) for d in nomes if d in DIAS_SEMANA)


def lote_minimo(params: dict, nome_loja: str) -> int:
    """Peças a partir das quais vale fechar um lote; 0 = qualquer quantidade."""
    return max(int((params["lojas"].get(nome_loja) or {}).get("lote_minimo") or 0), 0)


def proximos_envios(dias: list, data_hoje, aberta=None, quantos: int = 2) -> list:
    """As próximas datas de envio, contando hoje. `aberta(date)`: a loja abre? Feriado não recebe carga."""
    hoje = pd.Timestamp(data_hoje).normalize()
    if not dias:
        return []
    datas = (hoje + pd.Timedelta(days=n) for n in range(7 * (quantos + 2)))
    return [d for d in datas if d.dayofweek in dias and (aberta is None or aberta(d.date()))][:quantos]


def cobertura_do_lote(params: dict, fase: str, nome_loja: str, data_hoje, aberta=None) -> int:
    """
    Dias que o lote precisa cobrir: até o envio SEGUINTE ao próximo. A cobertura da
    fase é o piso, para um envio que atrase não deixar a loja descoberta.
    """
    envios = proximos_envios(dias_de_envio(params, fase, nome_loja), data_hoje, aberta)
    intervalo = (envios[1] - pd.Timestamp(data_hoje).normalize()).days if len(envios) > 1 else 0
    return max(cobertura_da_fase(params, fase), intervalo)


def fecha_atado_acima_do_limite(params: dict, nome_loja: str) -> bool:
    """O lote pode passar da capacidade em peças para não abrir atado? Sem cadastro, sim."""
    return (params["lojas"].get(nome_loja) or {}).get("fechar_atado") is not False


def janela_protecao_dias(params: dict, fase: str, nome_loja: str) -> int:
    """Cobertura da fase + prazo de entrega da loja (dias). Nunca menor que 1."""
    cobertura = (params.get("cobertura_loja") or {}).get(nome_loja) or cobertura_da_fase(params, fase)
    prazo = (params["lojas"].get(nome_loja) or {}).get("prazo_entrega_dias") or 0
    return max(int(cobertura) + int(prazo), 1)


def gavetas_da_loja(params: dict, nome_loja: str):
    """Nº de gavetas cadastradas da loja; None = sem cadastro (sem teto de espaço)."""
    valor = (params["lojas"].get(nome_loja) or {}).get("gavetas")
    return None if valor is None else max(int(valor), 0)


def tipo_do_produto(colegio: str, super_categoria: str, descricao: str) -> str:
    """
    Fardamento é o que tem colégio ou super categoria. O resto é revenda: tênis,
    que tem espaço próprio, e miudeza (meia, cueca, papelaria), que quase não ocupa.
    """
    if str(colegio).strip() or str(super_categoria).strip():
        return FARDAMENTO
    nome = str(descricao).strip().lower().replace("ê", "e")
    return TENIS if nome.startswith("tenis") else MIUDEZA


def capacidade_de_tenis(params: dict, nome_loja: str):
    """Pares de tênis que cabem na loja; None = sem teto."""
    valor = (params["lojas"].get(nome_loja) or {}).get("capacidade_tenis")
    return None if valor is None else max(int(valor), 0)


def capacidade_da_loja(params: dict, nome_loja: str):
    """
    Peças de FARDAMENTO que cabem na loja inteira (arara, nichos e fundo), para a
    loja sem gavetas; None = sem teto. Com gavetas cadastradas, são elas que mandam.
    """
    valor = (params["lojas"].get(nome_loja) or {}).get("capacidade_pecas")
    if valor is None or gavetas_da_loja(params, nome_loja) is not None:
        return None
    return max(int(valor), 0)


def capacidade_da_gaveta(params: dict, super_categoria: str) -> int:
    """Peças que cabem numa gaveta daquela super categoria (→ `_padrao` → 50)."""
    cap = params["capacidade_gaveta"]
    valor = cap.get(str(super_categoria).strip()) or cap.get(CAPACIDADE_PADRAO) or 50
    return max(int(valor), 1)


def vaga_da_super_categoria(params: dict, super_categoria: str) -> float:
    """Fração de gaveta que o modelo ocupa: inteira, meia ou nenhuma (só arara)."""
    sc = str(super_categoria).strip()
    if sc in params["so_arara"]:
        return 0.0
    return MEIA_VAGA if sc in params["meia_gaveta"] else VAGA_INTEIRA


def arara_maxima(params: dict, super_categoria: str) -> int:
    """Peças por tamanho que a arara aguenta: o limite do tipo só-arara ou o geral."""
    return params["so_arara"].get(str(super_categoria).strip(), int(params["exposicao_maxima"]))


def capacidade_da_vaga(params: dict, super_categoria: str) -> int:
    """Peças que cabem na VAGA do modelo: a gaveta, a metade dela ou zero (só arara)."""
    vaga = vaga_da_super_categoria(params, super_categoria)
    return max(int(capacidade_da_gaveta(params, super_categoria) * vaga), 1) if vaga else 0


def mapa_confirmado(params: dict, nome_loja: str):
    """
    Conjunto de modelos com gaveta no mapa confirmado da loja; None = nunca
    confirmado (vale a sugestão). Mapa confirmado VAZIO é uma decisão: devolve set().
    """
    if nome_loja not in params["mapa_gavetas"]:
        return None
    return {str(m).strip() for m in (params["mapa_gavetas"][nome_loja] or []) if str(m).strip()}


# =====================================================================
# Demanda por loja
# =====================================================================

def participacao_por_loja(dados: dict, config: dict) -> tuple:
    """
    Fatia de cada loja na venda de cada SKU, na MESMA janela em que o motor de
    demanda ancorou: a última alta completa; para o SKU sem venda na alta
    (só-de-baixa), os meses de baixa do período histórico.

    O denominador é a rede inteira (todas as lojas do Bling, inclusive a venda
    institucional), então o que não é de nenhuma loja física sai sozinho: a
    soma das participações de Natal + Mossoró pode ser < 1.

    Retorna `(participacao, pa)`:
      participacao[(id_produto, loja_id)] = fração 0-1
      pa[id_produto] = peças por pedido do SKU na rede (mín. 1.0)
    """
    itens = demanda.restringir_a_ativos(dados)["itens"]
    mapa_loja = dados["pedidos"].set_index("ID")["Loja ID"].to_dict()

    it = itens[["ID_produto", "ID_pedido", "Quantidade", "Data"]].copy()
    it["loja"] = it["ID_pedido"].map(mapa_loja).fillna("").astype(str).str.strip()

    temporada = demanda._ultima_temporada_alta(config)
    na_alta = pd.Series(False, index=it.index)
    for ts in temporada.values():
        na_alta |= (it["Data"].dt.year == ts.year) & (it["Data"].dt.month == ts.month)

    cfg_plan = config.get("planejamento", {}) or {}
    dt_ini = pd.Timestamp(str(cfg_plan.get("periodo_historico_inicio", "2025-01-01")))
    dt_fim = pd.Timestamp(str(cfg_plan.get("periodo_historico_fim", "2026-02-28")))
    na_baixa = ((it["Data"] >= dt_ini) & (it["Data"] <= dt_fim)
                & ~it["Data"].dt.month.isin(set(temporada.keys())))

    participacao, pa = {}, {}
    ja_resolvidos = set()
    for base in (it[na_alta], it[na_baixa]):     # a alta tem prioridade
        rede = base.groupby("ID_produto")["Quantidade"].sum()
        pedidos = base.groupby("ID_produto")["ID_pedido"].nunique()
        loja = base.groupby(["ID_produto", "loja"])["Quantidade"].sum()
        novos = {idp for idp, q in rede.items() if q > 0 and idp not in ja_resolvidos}
        for (idp, id_loja), q in loja.items():
            if idp in novos and id_loja:
                participacao[(idp, id_loja)] = float(q) / float(rede[idp])
        for idp in novos:
            n_ped = int(pedidos.get(idp, 0))
            pa[idp] = max(float(rede[idp]) / n_ped, 1.0) if n_ped > 0 else 1.0
        ja_resolvidos |= novos
    return participacao, pa


def demanda_da_janela(demanda_por_mes: dict, fracoes: list) -> float:
    """
    Demanda nos dias da janela: Σ demanda do mês × fração de dias do mês dentro
    da janela. `fracoes` = saída de `demanda.fracionar_janela_por_mes` (a janela
    olha para FRENTE, então no fim de dezembro já carrega janeiro).
    """
    return float(sum(float(demanda_por_mes.get(mes, 0.0)) * fracao for mes, fracao in fracoes))


def seguranca_loja(demanda_janela: float, pa: float, nivel_servico: float) -> float:
    """
    Segurança = Fator de Serviço × √(demanda da janela × PA).

    A venda de loja é intermitente (o SKU mediano sai 1×/semana no pico) e em
    pacotes (um cliente leva várias peças): é um Poisson composto, cuja variância
    é ≈ demanda × peças por atendimento. Substitui o desvio-padrão diário medido
    em anos de histórico, que media sazonalidade e não ruído.
    """
    if demanda_janela <= 0:
        return 0.0
    fator = demanda._nivel_para_z(nivel_servico)
    return fator * math.sqrt(demanda_janela * max(float(pa), 1.0))


def alvo_ideal(demanda_janela: float, seguranca: float, exposicao_minima: int) -> int:
    """Quanto a loja guardaria se espaço não fosse problema (nunca abaixo da exposição)."""
    return max(int(exposicao_minima), math.ceil(demanda_janela + seguranca - 1e-9))


# =====================================================================
# Sortimento (quais colégios cada loja atende)
# =====================================================================

def sortimento_efetivo(params: dict, nomes_lojas: list, colegios_vendidos: dict) -> tuple:
    """
    Colégios de cada loja. Loja COM chave em `reposicao.sortimento` usa o
    cadastro (lista vazia = não atende nada); loja SEM chave cai no derivado das
    vendas (`colegios_vendidos[nome]`), para a tela funcionar antes do cadastro.

    Retorna `(sortimento, origem)`: {loja: set(colégios)}, {loja: "cadastro"|"vendas"}.
    """
    cadastro = params["sortimento"]
    sortimento, origem = {}, {}
    for nome in nomes_lojas:
        if nome in cadastro:
            sortimento[nome] = {str(c).strip() for c in (cadastro[nome] or []) if str(c).strip()}
            origem[nome] = ORIGEM_CADASTRO
        else:
            sortimento[nome] = set(colegios_vendidos.get(nome) or set())
            origem[nome] = ORIGEM_VENDAS
        sortimento[nome] -= params["encerrando"]      # vale mesmo marcado no cadastro
    return sortimento, origem


def vendas_por_colegio_loja(dados: dict, config: dict, data_hoje, meses: int = 12) -> dict:
    """{nome_loja: {colégio: peças}} vendidas na loja nos últimos `meses`."""
    itens = demanda.restringir_a_ativos(dados)["itens"]
    detalhes = demanda.aplicar_alias_colegio(dados["detalhes"], config)
    mapa_loja = dados["pedidos"].set_index("ID")["Loja ID"].to_dict()
    mapa_colegio = detalhes.set_index("ID_produto")["Marca_sku"].to_dict()

    corte = pd.Timestamp(data_hoje) - pd.DateOffset(months=meses)
    recentes = itens[itens["Data"] >= corte]
    vendas = pd.DataFrame({
        "loja": recentes["ID_pedido"].map(mapa_loja).fillna("").astype(str).str.strip(),
        "colegio": recentes["ID_produto"].map(mapa_colegio).fillna("").astype(str).str.strip(),
        "qtd": recentes["Quantidade"],
    })
    por_loja = vendas[vendas["colegio"] != ""].groupby(["loja", "colegio"])["qtd"].sum()

    resultado = {}
    for loja_cfg in config["depositos"]["lojas"]:
        id_loja = str(loja_cfg["loja_id"]).strip()
        resultado[loja_cfg["nome"]] = {
            colegio: float(q) for (loja, colegio), q in por_loja.items() if loja == id_loja}
    return resultado


def colegios_vendidos_por_loja(dados: dict, config: dict, data_hoje, meses: int = 12,
                               min_pecas: int = MIN_PECAS_SORTIMENTO) -> dict:
    """
    {nome_loja: set(colégios)} com ao menos `min_pecas` vendidas na loja nos
    últimos `meses` — a sugestão de sortimento, e o que vale enquanto a loja não
    tem cadastro.
    """
    vendas = vendas_por_colegio_loja(dados, config, data_hoje, meses)
    return {loja: {c for c, q in por_colegio.items() if q >= min_pecas}
            for loja, por_colegio in vendas.items()}


# =====================================================================
# Espaço (gavetas)
# =====================================================================

def sugerir_mapa(venda_alta: dict, vaga_por_modelo: dict, n_gavetas) -> set:
    """
    Modelos que merecem gaveta: UMA vaga cada, de quem mais vende na alta para
    quem menos vende, até as gavetas da loja acabarem.

    `venda_alta` = {modelo: peças previstas na alta inteira, nesta loja}. É um
    perfil anual, de propósito: a venda dos próximos dias oscila com o calendário
    e fazia o mapa trocar de dono a cada semana. Uma vaga por modelo cobre mais
    da venda do que dar várias aos campeões (80% × 65% em Natal).

    Vaga 0 (só arara) e modelo sem venda na alta ficam fora — produto novo entra
    pelo ajuste manual. Quem não cabe na meia gaveta que sobrou cede a vez a um
    modelo menor.
    """
    livres = max(int(round(float(n_gavetas or 0) * 2)), 0)      # em meias-gavetas
    escolhidos = set()
    for modelo in sorted(venda_alta, key=lambda m: (-venda_alta[m], str(m))):
        meias = int(round(float(vaga_por_modelo.get(modelo, VAGA_INTEIRA)) * 2))
        if venda_alta[modelo] <= 0 or meias == 0 or meias > livres:
            continue
        escolhidos.add(modelo)
        livres -= meias
    return escolhidos


def aplicar_teto_espaco(ideais: dict, exposicao_minima: int, pecas_cobertas: int,
                        exposicao_maxima: int = None) -> dict:
    """
    Alvo de cada SKU do modelo dado o fundo que as gavetas cobrem.

    Fundo todo coberto → alvo = ideal. Coberto em parte → cada tamanho recebe a
    sua proporção do que cabe (maiores restos levam as sobras, para a soma fechar
    exatamente no que cabe). Sem gaveta → fica na exposição.

    O que a gaveta não cobriu ainda pode ir para a arara, que expande de
    `exposicao_minima` até `exposicao_maxima` peças por tamanho "se necessário"
    — por isso essa folga entra DEPOIS da gaveta, nunca no lugar dela.
    """
    folga = max(int(exposicao_maxima if exposicao_maxima is not None else exposicao_minima)
                - int(exposicao_minima), 0)
    base = {sku: min(int(ideal), int(exposicao_minima)) for sku, ideal in ideais.items()}
    fundo = {sku: max(int(ideal) - base[sku], 0) for sku, ideal in ideais.items()}
    total = sum(fundo.values())
    cabe = max(int(pecas_cobertas), 0)
    if total <= cabe:
        return {sku: int(ideal) for sku, ideal in ideais.items()}

    cota = {sku: f * cabe / total for sku, f in fundo.items()}
    extra = {sku: int(math.floor(c)) for sku, c in cota.items()}
    sobra = cabe - sum(extra.values())
    for sku in sorted(cota, key=lambda s: (-(cota[s] - extra[s]), str(s)))[:sobra]:
        extra[sku] += 1
    return {sku: base[sku] + extra[sku] + min(folga, max(fundo[sku] - extra[sku], 0)) for sku in ideais}


def alvos_para_encher(skus: dict, espaco: int) -> dict:
    """
    Sobe o alvo dos tamanhos de UM modelo até lotar `espaco` (arara + vaga da gaveta).

    `skus` = {sku: {"tera", "alvo", "extra", "venda"}}: o que a loja terá só com a
    cobertura (o que o CD não tem não guarda lugar), alvo da cobertura (o piso,
    nunca desce), peças que o CD pode mandar ALÉM da necessidade de todas as
    lojas, e o que a loja vende (teto contra encalhe).
    A peça vai, uma a uma, ao tamanho com menos estoque para o que vende; quem
    acabou no CD ou bateu no teto cede o lugar aos outros tamanhos.
    """
    nivel = {s: max(int(math.floor(d["tera"])), 0) for s, d in skus.items()}
    subiu = dict.fromkeys(skus, 0)
    livre = int(espaco) - sum(nivel.values())
    while livre > 0:
        podem = [s for s, d in skus.items()
                 if subiu[s] < d["extra"] and nivel[s] < math.ceil(d["venda"] - 1e-9)]
        if not podem:
            break
        s = min(podem, key=lambda x: (nivel[x] / skus[x]["venda"], str(x)))
        nivel[s] += 1
        subiu[s] += 1
        livre -= 1
    return {s: max(nivel[s], int(d["alvo"])) if subiu[s] else int(d["alvo"]) for s, d in skus.items()}


def encher_loja(skus: dict, livre: int, atado: int = 0) -> dict:
    """
    Reparte as `livre` peças que ainda cabem na loja para que todos os tamanhos
    durem o mesmo tempo: a vez é sempre de quem tem menos estoque para o que vende.

    `skus` = {sku: {"tera", "sai", "extra", "cd", "venda"}}: o que a loja terá com a
    cobertura, quanto disso já sai do CD, peças que o CD pode mandar ALÉM da
    necessidade das lojas, saldo do CD e o que a loja vende (teto contra encalhe).
    A cada vez sai o bastante para fechar o atado (`separar_em_atados`); se fechar
    não cabe, vai peça solta. Retorna {sku: peças a mais}.
    """
    livre, atado = max(int(livre), 0), int(atado or 0)
    mais = dict.fromkeys(skus, 0)
    nivel = {s: max(int(math.floor(d["tera"])), 0) for s, d in skus.items()}

    def passo(s) -> int:
        d = skus[s]
        cabe = min(livre, int(d["extra"]) - mais[s], math.ceil(d["venda"] - 1e-9) - nivel[s])
        if cabe <= 0:
            return 0
        if atado > 1:
            menor, sai = max(int(d["cd"]), 0) % atado, int(d["sai"]) + mais[s]
            fecha = next(n for n in range(1, atado + 1) if (sai + n) % atado in (0, menor))
            if fecha <= cabe:
                return fecha
            if mais[s] or sai % atado in (0, menor):
                return 0                      # já está em atados: não abrir outro por sobra
        return 1 if atado <= 1 else cabe

    fila = set(skus)
    while livre > 0 and fila:
        s = min(fila, key=lambda x: (nivel[x] / skus[x]["venda"] if skus[x]["venda"] > 0 else math.inf, str(x)))
        n = passo(s)
        if n <= 0:
            fila.discard(s)
            continue
        nivel[s] += n
        mais[s] += n
        livre -= n
    return mais


# =====================================================================
# Rateio do CD e excesso
# =====================================================================

def ratear_cd(necessidades: dict, estoques: dict, venda_diaria: dict, saldo_cd) -> dict:
    """
    Divide o saldo do CD entre as lojas que precisam do mesmo SKU.

    Se o CD cobre todo mundo, cada loja leva o que precisa. Se não, a peça vai,
    uma a uma, para QUEM VAI ZERAR PRIMEIRO: a loja com menos dias de cobertura
    `(estoque + já alocado) ÷ venda diária`. Loja sem venda prevista fica por
    último; empate → maior necessidade restante. Garante Σ alocado ≤ saldo.
    """
    saldo = max(int(saldo_cd), 0)
    restante = {loja: max(int(n), 0) for loja, n in necessidades.items()}
    alocado = {loja: 0 for loja in necessidades}
    if sum(restante.values()) <= saldo:
        return dict(restante)

    def cobertura(loja):
        taxa = float(venda_diaria.get(loja) or 0.0)
        if taxa <= 0:
            return math.inf
        return (max(float(estoques.get(loja) or 0.0), 0.0) + alocado[loja]) / taxa

    ordem = {loja: i for i, loja in enumerate(necessidades)}
    while saldo > 0:
        candidatas = [loja for loja, n in restante.items() if n > 0]
        if not candidatas:
            break
        escolhida = min(candidatas, key=lambda l: (cobertura(l), -restante[l], ordem[l]))
        alocado[escolhida] += 1
        restante[escolhida] -= 1
        saldo -= 1
    return alocado


def separar_em_atados(separar: dict, folga: dict, saldo_cd, atado: int) -> dict:
    """
    Ajusta o que sai do CD para não desfazer atado.

    O CD guarda o SKU em atados de `atado` peças e o que sobra num atado menor
    (24 = 4 de 5 + 1 de 4). Sem desfazer nada saem múltiplos de `atado`, com ou
    sem o atado menor inteiro. A quantidade SOBE para a próxima dessas se couber
    na `folga` da loja (peças a mais que ela pode receber) e no saldo do CD; se
    não couber, sai o pedido exato, em peças soltas — nunca desce, para o
    arredondamento não criar falta na loja.

    Retorna {loja: {"qtd", "atados", "menor", "soltas", "desfaz"}}: atados
    fechados, peças do atado menor levado inteiro, peças soltas, e se foi preciso
    abrir um atado fechado. `atado` ≤ 1 desliga (tudo sai solto).
    """
    atado = int(atado or 0)
    saldo = max(int(saldo_cd), 0)
    livre = saldo - sum(separar.values())
    menor = saldo % atado if atado > 1 else 0         # zera quando alguém o leva ou abre
    saida = {}
    for loja in sorted(separar, key=lambda l: -separar[l]):
        q = int(separar[loja])
        if q <= 0 or atado <= 1:
            saida[loja] = {"qtd": q, "atados": 0, "menor": 0, "soltas": q, "desfaz": False}
            continue
        teto = q + max(min(folga.get(loja, 0), livre), 0)
        for v in range(q, q + atado):
            resto = v % atado
            if v <= teto and (resto == 0 or resto == menor):
                saida[loja] = {"qtd": v, "atados": v // atado, "menor": resto, "soltas": 0, "desfaz": False}
                livre -= v - q
                menor = 0 if resto else menor
                break
        else:
            soltas = q % atado
            saida[loja] = {"qtd": q, "atados": q // atado, "menor": 0, "soltas": soltas,
                           "desfaz": soltas > menor}
            menor = 0
    return saida


def descrever_atados(atados: int, menor: int, soltas: int) -> str:
    """"2 atados" · "1 atado + atado de 3" · "1 atado + 2 soltas"."""
    if menor == 1:                       # atado de uma peça é peça solta
        menor, soltas = 0, soltas + 1
    partes = []
    if atados:
        partes.append(f"{atados} atado{'s' if atados > 1 else ''}")
    if menor:
        partes.append(f"atado de {menor}")
    if soltas:
        partes.append(f"{soltas} solta{'s' if soltas > 1 else ''}")
    return " + ".join(partes)


def venda_das_altas(dados: dict, config: dict, quantas: int = 2) -> dict:
    """
    {(id_produto, loja_id): venda da MELHOR das últimas `quantas` altas completas}.
    Mais de uma porque alta sem venda pode ter sido falta da peça na loja.
    """
    itens = demanda.restringir_a_ativos(dados)["itens"]
    mapa_loja = dados["pedidos"].set_index("ID")["Loja ID"].to_dict()
    it = itens[["ID_produto", "ID_pedido", "Quantidade", "Data"]]
    mes = it["Data"].dt.year * 12 + it["Data"].dt.month
    melhor = {}
    for atras in range(quantas):
        meses = {(ts.year - atras) * 12 + ts.month for ts in demanda._ultima_temporada_alta(config).values()}
        da_alta = it[mes.isin(meses)]
        loja = da_alta["ID_pedido"].map(mapa_loja).fillna("").astype(str).str.strip()
        for k, q in da_alta.groupby([da_alta["ID_produto"], loja])["Quantidade"].sum().items():
            melhor[k] = max(float(q), melhor.get(k, 0.0))
    return melhor


def piso_da_loja(alvo: int, demanda_horizonte: float, reserva_alta: float = 0.0, reserva_tamanho: int = 1) -> int:
    """Peças de um tamanho que a loja nunca devolve (ver `excesso_loja`)."""
    return max(int(alvo), math.ceil(max(float(demanda_horizonte), float(reserva_alta)) - 1e-9), int(reserva_tamanho))


def tudo_do_cd(estoque_loja, saldo_cd, piso: int, atado: int) -> int:
    """
    Peças a mandar do colégio marcado "tudo do CD": o saldo inteiro, parando no `piso` —
    além dele o recolhimento traria a peça de volta. Se parar antes, não abre atado.
    """
    saldo = max(int(saldo_cd), 0)
    qtd = max(min(saldo, int(math.floor(piso - float(estoque_loja)))), 0)
    if atado > 1:
        while qtd % atado not in (0, saldo % atado):
            qtd -= 1
    return qtd


def excesso_loja(estoque_loja, alvo: int, demanda_horizonte: float, em_sortimento: bool,
                 reserva_alta: float = 0.0, reserva_tamanho: int = 1) -> int:
    """
    Peças que podem voltar ao CD. Fica na loja o maior entre o alvo, o que ela vende no
    horizonte (`recolher_horizonte_dias`) e uma ALTA INTEIRA (`reserva_alta`): a janela
    em dias, sozinha, em abril recolheria o que dezembro vende. Mesmo sem venda, fica
    `reserva_tamanho` de cada tamanho, caso apareça procura. Fora do sortimento, todo o estoque é excesso.
    """
    estoque = max(float(estoque_loja or 0), 0.0)
    if not em_sortimento:
        return int(math.floor(estoque))
    return max(int(math.floor(estoque - piso_da_loja(alvo, demanda_horizonte, reserva_alta, reserva_tamanho))), 0)
