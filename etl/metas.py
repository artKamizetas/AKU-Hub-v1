"""
metas.py — Motor puro de Metas Escalonadas (Prata/Ouro/Diamante) por loja.

Sem streamlit, sem pandas — só dicts, testável sem fixtures pesadas. Consumido
por etl/daily.py (monta os DataFrames) e pages/5_Configuracoes.py (valida antes
de salvar). Modelo e decisões em docs/requisitos/metas-escalonadas.md.

Meta é definida SÓ por loja (config["daily"]["metas_mensais"]); a meta do
vendedor é uma COTA (fração) da meta da loja: sugerida pelo peso do nível
(config["daily"]["niveis_vendedor"]) × fator individual × dias trabalhados e,
depois de "Definir cotas", congelada no mês — quem entra depois ganha a sua
sem mexer na dos outros. Atribuição com vigência mensal em
config["daily"]["vendedores_loja"].
Colégio não tem meta cadastrada — é só recorte do realizado (feito em daily.py).

Uso:
    from etl import metas
    m = metas.metas_da_loja(config, "Natal", "2026-08")
    cal = metas.calendario_da_loja(config, "Natal")
    dec, tot = metas.dias_de_loja_no_mes(2026, 8, 12, [cal])
    resumo = metas.resumo_faturamento(vendido=42000, metas=m["faturamento"],
                                       dias_decorridos=dec, dias_totais=tot)
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

NIVEIS = ("prata", "ouro", "diamante")
NOMES_NIVEL = {"prata": "Prata", "ouro": "Ouro", "diamante": "Diamante"}


# ---------------------------------------------------------------------
# Competência
# ---------------------------------------------------------------------

def chave_competencia(ano: int, mes: int) -> str:
    """(2026, 1) -> '2026-01'. String ordenável, chave JSON válida."""
    return f"{int(ano):04d}-{int(mes):02d}"


# ---------------------------------------------------------------------
# Metas da loja
# ---------------------------------------------------------------------

def _normalizar_niveis(bloco: dict) -> dict:
    """Garante as 3 chaves (prata/ouro/diamante) como float, faltantes None."""
    return {n: (float(bloco[n]) if bloco.get(n) is not None else None) for n in NIVEIS}


def metas_da_loja(config: dict, loja: str, competencia: str) -> dict:
    """
    Metas de faturamento e PA da loja na competência.

    Retorna {"faturamento": {prata,ouro,diamante} | None,
             "pa": {prata,ouro,diamante} | None,
             "origem": "configurada" | "estimada" | "ausente"}

    - "configurada": veio de daily.metas_mensais[competencia][loja].
    - "estimada": fallback do formato legado daily.metas[loja] (só faturamento,
      Ouro = valor legado, Prata = 0.85x, Diamante = 1.20x; PA fica None).
    - "ausente": nenhuma fonte tem essa loja/competência.
    """
    cfg_daily = config.get("daily", {}) or {}
    bloco_mes = (cfg_daily.get("metas_mensais") or {}).get(competencia) or {}
    bloco_loja = bloco_mes.get(loja)

    if bloco_loja:
        fat_bruto = bloco_loja.get("faturamento") or {}
        pa_bruto = bloco_loja.get("pa") or {}
        fat = _normalizar_niveis(fat_bruto) if fat_bruto else None
        pa = _normalizar_niveis(pa_bruto) if pa_bruto else None
        if fat or pa:
            return {"faturamento": fat, "pa": pa, "origem": "configurada"}

    legado = (cfg_daily.get("metas") or {}).get(loja)
    if legado is not None and float(legado) > 0:
        ouro = float(legado)
        return {
            "faturamento": {"prata": round(ouro * 0.85, 2), "ouro": ouro, "diamante": round(ouro * 1.20, 2)},
            "pa": None,
            "origem": "estimada",
        }

    return {"faturamento": None, "pa": None, "origem": "ausente"}


# ---------------------------------------------------------------------
# Atribuição vendedor → loja (vigência mensal, herda do mês anterior)
#
# Entrada por vendedor em daily.vendedores_loja[competência][vendedor_id]:
#   loja, ativo
#   nivel   — chave de daily.niveis_vendedor (peso do nível); ausente = 1,0
#   peso    — fator INDIVIDUAL sobre o nível (jornada: 1,0 cheia, 0,5 meio
#             período). Dados antigos (sem nível) têm peso 1 → mesmo resultado.
#   inicio / fim — dia de entrada/saída no mês (ausente = mês inteiro)
#   cota    — fração da meta da loja CONGELADA ao definir o mês (só existe
#             depois de "Definir cotas"); é ela que governa a meta.
#   meta_definida / meta_loja_definida / definida_em / origem_cota — trilha de
#             auditoria: o R$ do vendedor e da loja no momento em que a cota
#             foi fixada. Não governam nada; servem para ver a meta da loja
#             mudar no meio do caminho.
# ---------------------------------------------------------------------

NIVEIS_VENDEDOR_PADRAO = {"Nível 1": 1.0, "Nível 2": 1.25, "Nível 3": 1.5}

# Campos que valem SÓ no mês em que foram gravados — não herdam.
CAMPOS_DO_MES = ("cota", "meta_definida", "meta_loja_definida", "definida_em",
                 "origem_cota", "inicio", "fim")

ORIGEM_DEFINICAO = "definicao"   # rateio fixado por "Definir cotas"
ORIGEM_ENTRADA = "entrada"       # entrou depois de definido (proporcional aos dias)
ORIGEM_MANUAL = "manual"         # cota digitada pelo gestor


def dias_do_mes(competencia: str) -> int:
    import calendar
    return calendar.monthrange(int(competencia[:4]), int(competencia[5:7]))[1]


def niveis_vendedor(config: dict) -> dict:
    """{nome do nível: peso}. Sem cadastro → NIVEIS_VENDEDOR_PADRAO."""
    bloco = (config.get("daily", {}) or {}).get("niveis_vendedor")
    if not bloco:
        return dict(NIVEIS_VENDEDOR_PADRAO)
    return {str(k): float(v) for k, v in bloco.items()}


def peso_efetivo(info: dict, niveis: dict) -> float:
    """Peso do nível × fator individual. Nível ausente ou fora do cadastro = 1,0."""
    base = float(niveis.get(info.get("nivel"), 1.0)) if info.get("nivel") else 1.0
    fator = info.get("peso")
    fator = 1.0 if fator is None else float(fator)
    return base * fator


def janela_dias(info: dict, dias_mes: int) -> tuple:
    """(primeiro, último) dia trabalhado no mês, com clamp em [1, dias_mes]."""
    ini = int(info.get("inicio") or 1)
    fim = int(info.get("fim") or dias_mes)
    ini = min(max(ini, 1), dias_mes)
    fim = min(max(fim, ini), dias_mes)
    return ini, fim


def fracao_mes(info: dict, dias_mes: int) -> float:
    ini, fim = janela_dias(info, dias_mes)
    return (fim - ini + 1) / dias_mes


def atribuicao_vendedores(config: dict, competencia: str) -> dict:
    """
    {vendedor_id: {...}} vigente na competência — a competência com edição
    mais recente <= a pedida (a chave 'AAAA-MM' ordena como string igual a
    uma data). Sem edição em nenhum mês anterior ou igual: {}.

    Herdado de outro mês: equipe, loja, nível e fator vêm junto; a COTA e
    a janela de dias não (são do mês em que foram definidas — cota nunca
    herda, como a meta da loja). Quem tinha `fim` (saiu) não é herdado.
    """
    origem = competencia_da_atribuicao(config, competencia)
    if origem is None:
        return {}
    bloco = ((config.get("daily", {}) or {}).get("vendedores_loja") or {}).get(origem) or {}
    if origem == competencia:
        return bloco
    herdado = {}
    for vid, info in bloco.items():
        if (info or {}).get("fim"):
            continue
        herdado[vid] = {k: v for k, v in (info or {}).items() if k not in CAMPOS_DO_MES}
    return herdado


def competencia_da_atribuicao(config: dict, competencia: str):
    """De qual competência vem a atribuição vigente (None = nenhuma)."""
    bloco = (config.get("daily", {}) or {}).get("vendedores_loja") or {}
    candidatas = sorted(k for k in bloco if k <= competencia)
    return candidatas[-1] if candidatas else None


def _equipe(atrib: dict, loja: str) -> dict:
    return {vid: info for vid, info in atrib.items()
            if info.get("loja") == loja and info.get("ativo", True)}


def loja_definida(atrib: dict, loja: str) -> bool:
    """A loja tem cotas congeladas no mês (algum ativo dela tem `cota`)."""
    return any(info.get("cota") is not None for info in _equipe(atrib, loja).values())


def _unidade_definida(equipe: dict, niveis: dict, dias_mes: int) -> float:
    """Cota por unidade de peso×dias da equipe DEFINIDA — é com ela que se
    sugere a cota de quem entra depois, sem mexer em ninguém."""
    base = [i for i in equipe.values()
            if i.get("cota") is not None and i.get("origem_cota", ORIGEM_DEFINICAO) == ORIGEM_DEFINICAO]
    if not base:
        base = [i for i in equipe.values() if i.get("cota") is not None]
    soma_w = sum(peso_efetivo(i, niveis) * fracao_mes(i, dias_mes) for i in base)
    soma_c = sum(float(i["cota"]) for i in base)
    return (soma_c / soma_w) if soma_w > 0 else 0.0


def cota_de_entrada(info: dict, equipe: dict, niveis: dict, dias_mes: int) -> float:
    """Cota sugerida para quem entra numa loja já definida: o mesmo valor por
    unidade de peso da equipe definida × peso do nível × dias restantes.
    Soma por cima (a equipe não cede) — a soma das cotas passa de 100%."""
    return peso_efetivo(info, niveis) * fracao_mes(info, dias_mes) * _unidade_definida(equipe, niveis, dias_mes)


def cotas_rateio(equipe: dict, niveis: dict, dias_mes: int) -> dict:
    """Rateio ao vivo: peso efetivo × fração do mês ÷ soma — fecha 100%."""
    w = {vid: peso_efetivo(i, niveis) * fracao_mes(i, dias_mes) for vid, i in equipe.items()}
    total = sum(w.values())
    return {vid: (v / total if total > 0 else 0.0) for vid, v in w.items()}


def cota_do_vendedor(atrib: dict, vendedor_id: str, loja: str, niveis: dict, dias_mes: int):
    """(cota, definida). Loja definida: a cota gravada (ou a de entrada, se o
    vendedor entrou sem ela). Não definida: rateio ao vivo. None = fora da equipe."""
    equipe = _equipe(atrib, loja)
    if vendedor_id not in equipe:
        return None, loja_definida(atrib, loja)
    if loja_definida(atrib, loja):
        info = equipe[vendedor_id]
        if info.get("cota") is not None:
            return float(info["cota"]), True
        return cota_de_entrada(info, equipe, niveis, dias_mes), True
    return cotas_rateio(equipe, niveis, dias_mes)[vendedor_id], False


def _escalar(metas_fat: dict, fator: float):
    if not metas_fat:
        return None
    return {n: (v * fator if v is not None else None) for n, v in metas_fat.items()}


def metas_do_vendedor(config: dict, vendedor_id: str, loja: str, competencia: str) -> dict:
    """
    Meta do vendedor = cota × meta da loja (faturamento, nos 3 níveis); PA
    repete a meta da loja (razão não se rateia).

    A cota é a CONGELADA quando a loja foi definida no mês (a meta de quem já
    estava não muda se alguém entra ou sai); antes disso é o rateio ao vivo
    por peso do nível × fator × dias trabalhados. Como a cota é uma fração,
    corrigir a meta da loja depois de definir propaga para os vendedores.
    """
    atrib = atribuicao_vendedores(config, competencia)
    niveis = niveis_vendedor(config)
    dias_mes = dias_do_mes(competencia)
    cota, definida = cota_do_vendedor(atrib, vendedor_id, loja, niveis, dias_mes)
    info = atrib.get(vendedor_id) or {}

    metas_loja = metas_da_loja(config, loja, competencia)
    fat_vendedor = _escalar(metas_loja["faturamento"], cota) if cota else None
    ini, fim = janela_dias(info, dias_mes)

    return {
        "faturamento": fat_vendedor,
        "pa": metas_loja["pa"],
        "origem": metas_loja["origem"],
        "peso": peso_efetivo(info, niveis) if cota is not None else 0.0,
        "loja": loja,
        "cota": cota,
        "definida": definida,
        "nivel": info.get("nivel") or "",
        "inicio": ini,
        "fim": fim,
    }


def _congelar(info: dict, cota: float, metas_fat: dict, origem: str, agora: str) -> dict:
    """Grava a cota (fração, governa) + o R$ do momento (auditoria)."""
    novo = dict(info)
    novo["cota"] = round(float(cota), 6)
    novo["meta_definida"] = _escalar(metas_fat, cota)
    novo["meta_loja_definida"] = dict(metas_fat) if metas_fat else None
    novo["definida_em"] = agora
    novo["origem_cota"] = origem
    return novo


class MetaDaLojaAusente(ValueError):
    """Não há meta de faturamento da loja no mês — nada a ratear."""


def definir_cotas(config: dict, competencia: str, loja: str, agora: str) -> dict:
    """
    Congela o rateio da loja no mês: cada ativo recebe cota = peso efetivo ×
    fração do mês ÷ soma (fecha 100%). Sobrescreve cotas anteriores da loja
    (é também o "Redefinir"). Opera sobre a atribuição VIGENTE (herdada vira
    edição própria do mês). Devolve o novo `vendedores_loja`; não muta.
    """
    metas_fat = metas_da_loja(config, loja, competencia)["faturamento"]
    if not metas_fat or not metas_fat.get("ouro"):
        raise MetaDaLojaAusente(f"{loja} não tem meta de faturamento em {competencia}.")
    niveis = niveis_vendedor(config)
    dias_mes = dias_do_mes(competencia)
    atrib = {vid: dict(i) for vid, i in atribuicao_vendedores(config, competencia).items()}
    equipe = _equipe(atrib, loja)
    if not equipe:
        raise ValueError(f"{loja} não tem vendedor ativo atribuído em {competencia}.")
    for vid, cota in cotas_rateio(equipe, niveis, dias_mes).items():
        atrib[vid] = _congelar(atrib[vid], cota, metas_fat, ORIGEM_DEFINICAO, agora)
    novo = dict((config.get("daily", {}) or {}).get("vendedores_loja") or {})
    novo[competencia] = atrib
    return novo


def auditoria_cotas(config: dict, competencia: str, loja: str):
    """Se a meta Ouro da loja mudou depois de alguma cota ser definida:
    {"definida": R$ na definição, "atual": R$ hoje}; senão None."""
    atrib = atribuicao_vendedores(config, competencia)
    atual = (metas_da_loja(config, loja, competencia)["faturamento"] or {}).get("ouro")
    for info in _equipe(atrib, loja).values():
        ref = (info.get("meta_loja_definida") or {}).get("ouro")
        if info.get("cota") is not None and ref is not None and atual is not None \
                and abs(float(ref) - float(atual)) > 0.005:
            return {"definida": float(ref), "atual": float(atual)}
    return None


# ---------------------------------------------------------------------
# Classificação de nível
# ---------------------------------------------------------------------

def classificar_nivel(realizado: float, metas: dict) -> dict:
    """
    {nivel, proximo_nivel, proximo_valor, falta, pct_do_proximo}

    - `metas` None -> tudo None (sem meta configurada).
    - `nivel`: maior nível ultrapassado ("Prata"/"Ouro"/"Diamante") ou None.
    - `proximo_nivel`/`proximo_valor`: o nível ainda não alcançado mais baixo;
      None quando já passou do Diamante (falta = 0, pct = 1.0 nesse caso).
    """
    if metas is None:
        return {"nivel": None, "proximo_nivel": None, "proximo_valor": None,
                "falta": None, "pct_do_proximo": None}

    # Soma de vendas em float: 21.999,9999999996 é R$ 22.000 e bate a meta
    realizado = round(float(realizado or 0), 6)
    nivel_atual = None
    proximo = None
    for n in NIVEIS:
        valor = metas.get(n)
        if valor is None:
            continue
        if realizado >= round(float(valor), 2):     # a cota gera meta com dízima; vale o valor exibido
            nivel_atual = NOMES_NIVEL[n]
        elif proximo is None:
            proximo = (NOMES_NIVEL[n], valor)

    if proximo is not None:
        prox_nome, prox_valor = proximo
        falta = max(prox_valor - realizado, 0.0)
        pct = (realizado / prox_valor) if prox_valor else None
    else:
        prox_nome, prox_valor = None, None
        falta = 0.0
        pct = 1.0

    return {"nivel": nivel_atual, "proximo_nivel": prox_nome, "proximo_valor": prox_valor,
            "falta": falta, "pct_do_proximo": pct}


# ---------------------------------------------------------------------
# Calendário de dias de loja (ritmo e projeção)
# ---------------------------------------------------------------------
# Defaults conferidos contra as vendas de 2025-26 (zero venda em todos estes
# dias). Sobrescrevíveis por config["daily"]["calendario"] — mesmas chaves.
# Sábado conta como dia inteiro (a loja passa a abrir o dia todo em dez/2026).
DIAS_FECHADOS_SEMANA_PADRAO = [6]          # 0=segunda … 6=domingo
FERIADOS_FIXOS_PADRAO = [                  # "MM-DD", todas as lojas
    "01-01", "04-21", "05-01", "09-07", "10-03", "10-12",
    "11-02", "11-15", "11-20", "12-24", "12-25", "12-31",
]
FERIADOS_MOVEIS_PADRAO = ["carnaval_segunda", "carnaval_terca", "cinzas",
                          "sexta_santa", "corpus_christi"]
FERIADOS_LOJA_PADRAO = {                   # municipais: só a loja da cidade
    "Natal": ["11-21"],                    # N. Sra. da Apresentação
    "Mossoró": ["09-30", "12-13"],         # Liberdade de Mossoró · Santa Luzia
}
_DESLOCAMENTO_PASCOA = {"carnaval_segunda": -48, "carnaval_terca": -47,
                        "cinzas": -46, "sexta_santa": -2, "corpus_christi": 60}


def pascoa(ano: int) -> date:
    """Domingo de Páscoa (algoritmo gregoriano anônimo / Meeus)."""
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = (h + l - 7 * m + 114) % 31 + 1
    return date(ano, mes, dia)


def calendario_da_loja(config: dict, loja: str) -> dict:
    """
    Calendário resolvido da loja: defaults do código ← config["daily"]["calendario"].

    Chaves aceitas no config (todas opcionais; presente = substitui o default):
      dias_fechados_semana: [6]          · feriados_fixos: ["MM-DD", …]
      feriados_moveis: ["sexta_santa", …] · feriados_loja: {loja: ["MM-DD"]}
      datas_fechadas: ["AAAA-MM-DD"]     · datas_abertas: ["AAAA-MM-DD"]
    `datas_abertas` vence tudo (abriu num feriado); `datas_fechadas` fecha um
    dia pontual (inventário, reforma).
    """
    cal = ((config or {}).get("daily") or {}).get("calendario") or {}

    def _ler(chave, padrao):
        v = cal.get(chave)
        return padrao if v is None else v

    feriados_loja = _ler("feriados_loja", FERIADOS_LOJA_PADRAO) or {}
    return {
        "fechados_semana": {int(d) for d in _ler("dias_fechados_semana", DIAS_FECHADOS_SEMANA_PADRAO)},
        "fixos": set(_ler("feriados_fixos", FERIADOS_FIXOS_PADRAO))
                 | set(feriados_loja.get(loja) or []),
        "moveis": set(_ler("feriados_moveis", FERIADOS_MOVEIS_PADRAO)),
        "fechadas": set(_ler("datas_fechadas", [])),
        "abertas": set(_ler("datas_abertas", [])),
    }


# Dia da semana cujo HORÁRIO mudou, e desde quando: {dia: "AAAA-MM-DD", …}.
# O sábado era de meio período e passou a ir até as 16h em 16/12/2026. O
# perfil hora a hora do dia típico (Daily) só pode comparar dias do MESMO
# horário. Sobrescrevível por daily.calendario.horario_mudou_em.
MUDANCA_HORARIO_PADRAO = {"sabado": "2026-12-16"}
_DIA_DA_SEMANA = {"segunda": 0, "terca": 1, "terça": 1, "quarta": 2, "quinta": 3,
                  "sexta": 4, "sabado": 5, "sábado": 5, "domingo": 6}


def inicio_do_horario(config: dict, dia: date):
    """
    Desde quando vale o horário de funcionamento deste dia da semana, ou None
    se ele nunca mudou. Só datas ≤ `dia` contam: um sábado antes da mudança
    continua sendo comparado aos sábados de meio período.
    """
    cal = ((config or {}).get("daily") or {}).get("calendario") or {}
    mudancas = cal.get("horario_mudou_em")
    if mudancas is None:
        mudancas = MUDANCA_HORARIO_PADRAO
    datas = [date.fromisoformat(str(d)) for nome, d in (mudancas or {}).items()
             if _DIA_DA_SEMANA.get(str(nome).strip().lower()) == dia.weekday()]
    vigentes = [d for d in datas if d <= dia]
    return max(vigentes) if vigentes else None


# Hora em que a loja FECHA (seg–sex 8h–17h, sábado 8h–16h, desde 16/12/2026).
# Sobrescrevível por daily.calendario.fechamento = {"semana": 17, "sabado": 16}.
FECHAMENTO_PADRAO = {"semana": 17, "sabado": 16}
# A última venda é registrada até ~30 min depois de a porta fechar (17:30 em 15/12).
TOLERANCIA_FECHAMENTO = timedelta(minutes=30)
FUSO_LOJA = ZoneInfo("America/Fortaleza")


def agora_na_loja() -> datetime:
    """Hora de Natal/Mossoró, sem fuso. O servidor do Cloud roda em UTC: a
    partir das 21h o `date.today()` dele já é amanhã."""
    return datetime.now(FUSO_LOJA).replace(tzinfo=None)


def dia_encerrado(config: dict, dia: date, momento: datetime) -> bool:
    """
    As vendas de `dia` estão completas num dado lido em `momento`? Passe a hora
    da LEITURA, não a do relógio: às 18h, um dado das 16h50 ainda é parcial.
    """
    if momento.date() != dia:
        return momento.date() > dia
    cal = ((config or {}).get("daily") or {}).get("calendario") or {}
    horas = {**FECHAMENTO_PADRAO, **(cal.get("fechamento") or {})}
    hora = float(horas["sabado" if dia.weekday() == 5 else "semana"])
    fecha = datetime(dia.year, dia.month, dia.day) + timedelta(hours=hora)
    return momento >= fecha + TOLERANCIA_FECHAMENTO


def loja_aberta(dia: date, calendario: dict) -> bool:
    """A loja abre neste dia? Exceção pontual > feriado > dia da semana."""
    iso = dia.isoformat()
    if iso in calendario["abertas"]:
        return True
    if iso in calendario["fechadas"]:
        return False
    if dia.weekday() in calendario["fechados_semana"]:
        return False
    if dia.strftime("%m-%d") in calendario["fixos"]:
        return False
    if calendario["moveis"]:
        p = pascoa(dia.year)
        for nome in calendario["moveis"]:
            desloc = _DESLOCAMENTO_PASCOA.get(nome)
            if desloc is not None and dia == p + timedelta(days=desloc):
                return False
    return True


def peso_do_dia(dia: date, calendarios: list) -> float:
    """Fração das lojas abertas no dia (1 loja → 0 ou 1). Lista vazia = 1."""
    if not calendarios:
        return 1.0
    return sum(1 for c in calendarios if loja_aberta(dia, c)) / len(calendarios)


def pesos_do_mes(ano: int, mes: int, calendarios: list) -> list:
    """[peso do dia 1, …, peso do último dia]."""
    n = dias_do_mes(chave_competencia(ano, mes))
    return [peso_do_dia(date(ano, mes, d), calendarios) for d in range(1, n + 1)]


def dias_de_loja_no_mes(ano: int, mes: int, dia_atual: int, calendarios: list,
                        inicio: int = 1, fim: int = None) -> tuple:
    """
    (dias de loja decorridos, dias de loja da janela) — o par que
    `resumo_faturamento` espera. `dia_atual` conta como decorrido; mês fechado
    = passe o último dia. `inicio`/`fim` recortam a janela do vendedor.
    """
    pesos = pesos_do_mes(ano, mes, calendarios)
    fim = len(pesos) if fim is None else min(int(fim), len(pesos))
    inicio = max(int(inicio), 1)
    totais = sum(pesos[inicio - 1:fim])
    decorridos = sum(pesos[inicio - 1:min(int(dia_atual), fim)]) if dia_atual >= inicio else 0.0
    return decorridos, totais


# ---------------------------------------------------------------------
# Resumos (classificação + projeção)
# ---------------------------------------------------------------------

def resumo_faturamento(vendido: float, metas: dict, dias_decorridos: float,
                       dias_totais: float) -> dict:
    """
    classificar_nivel(vendido, metas) + run_rate (projeção linear),
    nivel_projetado e ritmo_necessario (falta / dias restantes — o número
    acionável: "precisa vender R$X/dia para bater o próximo nível").

    Os dias são DIAS DE LOJA (`dias_de_loja_no_mes`), não de calendário: a
    loja não abre domingo nem feriado, e dividir a falta pelos dias de
    calendário prometia um R$/dia ~20% menor que o necessário (dez/2026). Podem
    ser fracionários — com várias lojas, o feriado municipal de uma vale meio
    dia. Hoje conta como decorrido (conservador: o R$/dia não conta com o que
    ainda vai entrar hoje; a projeção não infla de manhã).
    """
    base = classificar_nivel(vendido, metas)
    dias_decorridos = float(dias_decorridos or 0)
    dias_totais = float(dias_totais or 0)

    run_rate = (vendido / dias_decorridos * dias_totais) if dias_decorridos > 0 else 0.0
    nivel_projetado = classificar_nivel(run_rate, metas)["nivel"] if metas else None

    dias_restantes = max(dias_totais - dias_decorridos, 0.0)
    if base["falta"] is None:
        ritmo_necessario = None
    elif base["falta"] <= 0:
        ritmo_necessario = 0.0
    elif dias_restantes > 1e-9:
        ritmo_necessario = base["falta"] / dias_restantes
    else:
        ritmo_necessario = None   # mês acabou sem bater — não há "por dia" que resolva

    return {**base, "vendido": float(vendido or 0), "run_rate": run_rate,
            "nivel_projetado": nivel_projetado, "ritmo_necessario": ritmo_necessario,
            "dias_restantes": dias_restantes}


def resumo_pa(pecas: float, pedidos: float, metas: dict) -> dict:
    """classificar_nivel sobre PA = peças/pedidos. Sem run rate (§2.3 da spec:
    o PA parcial do mês já É a projeção — não é uma soma que acelera)."""
    pedidos = float(pedidos or 0)
    pa = (float(pecas or 0) / pedidos) if pedidos > 0 else 0.0
    base = classificar_nivel(pa, metas)
    return {**base, "pa": pa, "pecas": float(pecas or 0), "pedidos": pedidos}


# ---------------------------------------------------------------------
# Agregação (multi-loja / multi-vendedor)
# ---------------------------------------------------------------------

def agregar_faturamento(linhas: list) -> dict:
    """linhas: [{"vendido": float, "metas": dict|None}, ...].
    Faturamento agrega por soma direta (meta e realizado)."""
    total_vendido = sum(float(l.get("vendido") or 0) for l in linhas)
    metas_soma = None
    for l in linhas:
        m = l.get("metas")
        if not m:
            continue
        if metas_soma is None:
            metas_soma = {n: 0.0 for n in NIVEIS}
        for n in NIVEIS:
            metas_soma[n] += float(m.get(n) or 0)
    return {"vendido": total_vendido, "metas": metas_soma}


def agregar_pa(linhas: list) -> dict:
    """linhas: [{"pecas": float, "pedidos": float, "metas": dict|None}, ...].
    PA NÃO é a média dos PAs — é Σpeças/Σpedidos. A meta agregada, pela mesma
    lógica, é a meta ponderada por pedidos (não a média simples das metas)."""
    total_pecas = sum(float(l.get("pecas") or 0) for l in linhas)
    total_pedidos = sum(float(l.get("pedidos") or 0) for l in linhas)
    pa = (total_pecas / total_pedidos) if total_pedidos > 0 else 0.0

    metas_soma = {n: 0.0 for n in NIVEIS}
    peso_total = 0.0
    tem_meta = False
    for l in linhas:
        m = l.get("metas")
        peso = float(l.get("pedidos") or 0)
        if m and peso > 0:
            tem_meta = True
            for n in NIVEIS:
                metas_soma[n] += float(m.get(n) or 0) * peso
            peso_total += peso

    metas_final = {n: metas_soma[n] / peso_total for n in NIVEIS} if (tem_meta and peso_total > 0) else None
    return {"pecas": total_pecas, "pedidos": total_pedidos, "pa": pa, "metas": metas_final}


# ---------------------------------------------------------------------
# Histórico de atingimento (série de competências)
# ---------------------------------------------------------------------

def competencias_anteriores(competencia: str, quantidade: int) -> list:
    """`quantidade` competências terminando em `competencia`, em ordem
    cronológica. Aritmética de calendário em ints — sem depender de pandas."""
    ano, mes = int(competencia[:4]), int(competencia[5:7])
    saida = []
    for passo in range(quantidade - 1, -1, -1):
        total = ano * 12 + (mes - 1) - passo
        saida.append(chave_competencia(total // 12, total % 12 + 1))
    return saida


def historico_atingimento(config: dict, lojas: list, realizado: dict,
                          competencias: list) -> list:
    """
    Classifica o nível conquistado em cada competência da série.

    `realizado`: {(competencia, loja): {"vendido", "pecas", "pedidos"}} —
    o que a página extrai do df_detalhado com um groupby só (barato: uma
    passada, não um processar_daily por mês).

    Devolve uma lista alinhada com `competencias`, cada item com o agregado
    das `lojas` e o nível de faturamento e de PA. Mês sem meta cadastrada sai
    com `nivel=None` e `tem_meta=False` — a lacuna é explícita, nunca um zero
    que pareceria desempenho ruim.
    """
    saida = []
    for comp in competencias:
        linhas_fat, linhas_pa, origens = [], [], set()
        for loja in lojas:
            r = realizado.get((comp, loja)) or {}
            m = metas_da_loja(config, loja, comp)
            origens.add(m["origem"])
            linhas_fat.append({"vendido": r.get("vendido", 0.0), "metas": m["faturamento"]})
            linhas_pa.append({"pecas": r.get("pecas", 0.0),
                              "pedidos": r.get("pedidos", 0.0), "metas": m["pa"]})
        agg_f = agregar_faturamento(linhas_fat)
        agg_p = agregar_pa(linhas_pa)
        cls_f = classificar_nivel(agg_f["vendido"], agg_f["metas"])
        cls_p = classificar_nivel(agg_p["pa"], agg_p["metas"]) if agg_p["pedidos"] else {"nivel": None}
        saida.append({
            "competencia": comp,
            "vendido": agg_f["vendido"],
            "pa": agg_p["pa"],
            "pecas": agg_p["pecas"],
            "pedidos": agg_p["pedidos"],
            "metas": agg_f["metas"],
            "nivel": cls_f["nivel"],
            "nivel_pa": cls_p["nivel"],
            "tem_meta": agg_f["metas"] is not None,
            # "configurada" só quando TODAS as lojas do recorte têm cadastro no
            # mês; se alguma caiu no fallback legado, o mês inteiro é "estimada".
            # Sem isso o gráfico exibiria a meta-fallback chapada nos 12 meses
            # como se fosse cadastro do gestor.
            "origem": ("configurada" if origens == {"configurada"}
                       else ("ausente" if origens == {"ausente"} else "estimada")),
        })
    return saida


# ---------------------------------------------------------------------
# Edição (transforma o que saiu do data_editor no dict persistido)
#
# Vivem aqui, e não na página, porque são o caminho de ESCRITA em
# app.parametros: um bug aqui corrompe a configuração de todo mundo.
# Puras → testáveis sem Streamlit e sem Supabase.
# ---------------------------------------------------------------------

def _niveis_da_linha(linha: dict, prefixo: str) -> dict | None:
    """Recorta {prata,ouro,diamante} de uma linha do editor pelo prefixo da
    métrica. Devolve None se os três vierem vazios — célula em branco é
    'não configurado', nunca zero (zero é uma meta legítima de valor zero)."""
    bloco = {}
    for nivel in NIVEIS:
        valor = linha.get(f"{prefixo}_{nivel}")
        # NaN do pandas não é igual a si mesmo — pega célula vazia sem importar pandas
        vazio = valor is None or (isinstance(valor, float) and valor != valor)
        bloco[nivel] = None if vazio else float(valor)
    return bloco if any(v is not None for v in bloco.values()) else None


def aplicar_edicao_metas(metas_mensais: dict, ano: int, loja: str,
                         linhas: list) -> tuple:
    """
    Aplica a edição de UMA loja em UM ano sobre o dict `metas_mensais`.

    `linhas`: dicts com `mes` (1-12) e as colunas `fat_*` / `pa_*` do editor.
    Devolve `(novo_dict, n_meses_configurados)`. Não muta a entrada.

    Regras: mês com as 6 células vazias REMOVE a meta daquela loja (é assim
    que o gestor apaga um mês); competência que ficou sem nenhuma loja sai do
    dict, para não deixar chave órfã. As demais lojas do mesmo mês e os
    demais anos passam intactos.
    """
    novo = {comp: dict(bloco or {}) for comp, bloco in (metas_mensais or {}).items()}
    n_meses = 0

    for linha in linhas:
        comp = chave_competencia(ano, int(linha["mes"]))
        fat = _niveis_da_linha(linha, "fat")
        pa = _niveis_da_linha(linha, "pa")
        bloco_mes = dict(novo.get(comp) or {})

        if fat is None and pa is None:
            bloco_mes.pop(loja, None)
        else:
            entrada = {}
            if fat:
                entrada["faturamento"] = fat
            if pa:
                entrada["pa"] = pa
            bloco_mes[loja] = entrada
            n_meses += 1

        if bloco_mes:
            novo[comp] = bloco_mes
        else:
            novo.pop(comp, None)

    return novo, n_meses


def _vazio(v) -> bool:
    return v is None or (isinstance(v, float) and v != v) or v == ""


def aplicar_edicao_vendedores(vendedores_loja: dict, competencia: str,
                              linhas: list, sem_atribuicao: str,
                              config: dict = None, agora: str = "") -> dict:
    """
    Aplica a atribuição vendedor→loja de UMA competência sobre o dict.

    `linhas`: dicts com `vendedor_id`, `loja`, `peso` (fator individual),
    `ativo` e, opcionais, `nivel`, `inicio`, `fim`, `cota_pct` (0–100).
    Linhas com loja == `sem_atribuicao` são descartadas. Competência que
    ficou vazia é REMOVIDA (volta a herdar do mês anterior). Não muta.

    Cotas (só com `config`): numa loja JÁ DEFINIDA no mês, quem já tinha cota
    na mesma loja a mantém — a menos que `cota_pct` tenha sido mudado (vira
    cota manual, com o R$ refeito pela meta atual). Quem chega à loja
    definida recebe a cota de entrada (ou a digitada). Em loja não definida,
    `cota_pct` é ignorado — cota só nasce de "Definir cotas".
    """
    novo = dict(vendedores_loja or {})
    dias_mes = dias_do_mes(competencia)
    anterior = (novo.get(competencia) or {}) if config is not None else {}
    niveis = niveis_vendedor(config) if config is not None else {}

    entrada = {}
    for linha in linhas:
        if linha.get("loja") == sem_atribuicao or _vazio(linha.get("loja")):
            continue
        info = {
            "loja": str(linha["loja"]),
            "peso": 1.0 if _vazio(linha.get("peso")) else float(linha["peso"]),
            "ativo": bool(linha["ativo"]),
        }
        if not _vazio(linha.get("nivel")):
            info["nivel"] = str(linha["nivel"])
        if not _vazio(linha.get("inicio")) and int(linha["inicio"]) > 1:
            info["inicio"] = int(linha["inicio"])
        if not _vazio(linha.get("fim")) and int(linha["fim"]) < dias_mes:
            info["fim"] = int(linha["fim"])
        entrada[str(linha["vendedor_id"])] = info

    if config is not None:
        # Unidade de cada loja definida, medida ANTES desta edição: quem
        # entra agora não pode mexer na régua de quem já estava.
        lojas_def = {l for l in {i.get("loja") for i in anterior.values()}
                     if loja_definida(anterior, l)}
        for vid, info in entrada.items():
            loja = info["loja"]
            if loja not in lojas_def:
                continue
            linha = next(l for l in linhas if str(l["vendedor_id"]) == vid)
            pct = linha.get("cota_pct")
            prev = anterior.get(vid) or {}
            metas_fat = metas_da_loja(config, loja, competencia)["faturamento"]
            if prev.get("loja") == loja and prev.get("cota") is not None:
                if not _vazio(pct) and abs(float(pct) / 100 - float(prev["cota"])) > 5e-5:
                    entrada[vid] = _congelar(info, float(pct) / 100, metas_fat, ORIGEM_MANUAL, agora)
                else:
                    entrada[vid] = {**info, **{k: prev[k] for k in CAMPOS_DO_MES
                                               if k in prev and k not in ("inicio", "fim")}}
            elif not _vazio(pct):
                entrada[vid] = _congelar(info, float(pct) / 100, metas_fat, ORIGEM_MANUAL, agora)
            else:
                cota = cota_de_entrada(info, _equipe(anterior, loja), niveis, dias_mes)
                entrada[vid] = _congelar(info, cota, metas_fat, ORIGEM_ENTRADA, agora)

    if entrada:
        novo[competencia] = entrada
    else:
        novo.pop(competencia, None)
    return novo


# ---------------------------------------------------------------------
# Atalhos de preenchimento da grade (usados pela 5_Configuracoes)
#
# Puros: recebem/devolvem a LISTA de linhas do editor. A UI só desenha o
# botão e persiste o resultado no preview de sessão.
# ---------------------------------------------------------------------

def _escalonar(ouro: float, prata_pct: float = 0.85, diamante_pct: float = 1.20) -> dict:
    """Deriva os três níveis a partir do Ouro (a âncora que o gestor pensa)."""
    return {"prata": round(ouro * prata_pct, 2), "ouro": round(ouro, 2),
            "diamante": round(ouro * diamante_pct, 2)}


def _vazia(linha: dict) -> bool:
    """Linha sem NENHUMA das 6 células de meta preenchidas."""
    for prefixo in ("fat", "pa"):
        for nivel in NIVEIS:
            v = linha.get(f"{prefixo}_{nivel}")
            if not (v is None or (isinstance(v, float) and v != v)):
                return False
    return True


def copiar_do_ano_anterior(linhas: list, metas_mensais: dict, ano: int,
                           loja: str, fator: float = 1.0) -> tuple:
    """
    Preenche a grade com as metas JÁ CADASTRADAS do ano anterior, opcionalmente
    multiplicadas por `fator` (1.10 = +10%).

    Diferente de `propor_do_realizado`, não depende do histórico de vendas —
    é o atalho que funciona mesmo com o realizado indisponível. Devolve
    `(novas_linhas, n_meses_copiados)`; não muta a entrada.
    """
    saida, copiados = [], 0
    for linha in linhas:
        nova = dict(linha)
        bloco = ((metas_mensais or {}).get(chave_competencia(ano - 1, int(linha["mes"])))
                 or {}).get(loja) or {}
        achou = False
        for prefixo, metrica in (("fat", "faturamento"), ("pa", "pa")):
            niveis = bloco.get(metrica) or {}
            for nivel in NIVEIS:
                v = niveis.get(nivel)
                if v is not None:
                    nova[f"{prefixo}_{nivel}"] = round(float(v) * fator, 2)
                    achou = True
        if achou:
            copiados += 1
        saida.append(nova)
    return saida, copiados


def replicar_nos_vazios(linhas: list) -> tuple:
    """
    Copia a PRIMEIRA linha preenchida para todos os meses ainda vazios.

    Atalho para a meta plana (mesma cifra o ano todo) — o gestor ajusta
    depois só os meses atípicos. Linhas já preenchidas nunca são
    sobrescritas. Devolve `(novas_linhas, n_meses_preenchidos)`.
    """
    modelo = next((l for l in linhas if not _vazia(l)), None)
    if modelo is None:
        return [dict(l) for l in linhas], 0

    campos = [f"{p}_{n}" for p in ("fat", "pa") for n in NIVEIS]
    saida, preenchidos = [], 0
    for linha in linhas:
        nova = dict(linha)
        if _vazia(linha):
            for campo in campos:
                nova[campo] = modelo.get(campo)
            preenchidos += 1
        saida.append(nova)
    return saida, preenchidos


# ---------------------------------------------------------------------
# Validação (usado por pages/5_Configuracoes.py antes de salvar)
# ---------------------------------------------------------------------

def validar_metas_mensais(metas_mensais: dict) -> list:
    """Lista de mensagens de erro; [] = válido. prata<=ouro<=diamante e >=0,
    só quando os 3 níveis de um bloco estão preenchidos (permite cadastro
    parcial em progresso sem barrar o save de outros meses)."""
    erros = []
    for comp, lojas in (metas_mensais or {}).items():
        for loja, blocos in (lojas or {}).items():
            for metrica in ("faturamento", "pa"):
                niveis = (blocos or {}).get(metrica) or {}
                p, o, d = niveis.get("prata"), niveis.get("ouro"), niveis.get("diamante")
                for nome, v in (("prata", p), ("ouro", o), ("diamante", d)):
                    if v is not None and v < 0:
                        erros.append(f"{comp} · {loja} · {metrica}.{nome} não pode ser negativo")
                if None not in (p, o, d) and not (p <= o <= d):
                    erros.append(
                        f"{comp} · {loja} · {metrica}: prata ({p}) ≤ ouro ({o}) ≤ diamante ({d}) violado"
                    )
    return erros
