"""
fechamento.py — O que falta para fechar o mês, e a foto do que foi pago.

PURO. Pendência BLOQUEIA quando o valor sairia errado (mês em andamento, pessoa sem
plano); as outras AVISAM e a diretoria decide se aceita.
"""

import json
import re
from datetime import datetime, timedelta

from etl import metas
from premiacao import planos
from premiacao.motor import _br, total

ABERTO, FECHADO, PAGO, REABERTO = "ABERTO", "FECHADO", "PAGO", "REABERTO"
VIVOS = (FECHADO, PAGO)
BLOQUEIA, AVISA = "bloqueia", "avisa"

MESES = ("Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto",
         "Setembro", "Outubro", "Novembro", "Dezembro")
# A pipeline Bling → Supabase roda de hora em hora: antes disso o último dia pode estar incompleto
ATRASO_ESPELHO = timedelta(minutes=90)


def nome_mes(competencia: str) -> str:
    return f"{MESES[int(competencia[5:7]) - 1]}/{competencia[:4]}"


def fim_do_mes(competencia: str) -> datetime:
    """Meia-noite da virada (hora da loja)."""
    ano, mes = int(competencia[:4]), int(competencia[5:7])
    return datetime(ano + mes // 12, mes % 12 + 1, 1)


def vivo(fechamentos: list) -> dict | None:
    return next((f for f in fechamentos if f["status"] in VIVOS), None)


def competencias(existentes: list, agora: datetime) -> list:
    """Meses oferecidos na tela, do mais novo ao mais antigo: os que têm plano, o atual e o anterior."""
    atual = agora.strftime("%Y-%m")
    anterior = (agora.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    return sorted({c for c in existentes if re.fullmatch(r"\d{4}-\d{2}", c)} | {atual, anterior}, reverse=True)


def competencia_inicial(com_plano: list, fechadas: list, agora: datetime) -> str:
    """O mês mais antigo que já acabou e ainda não foi fechado; sem nenhum, o atual."""
    atual = agora.strftime("%Y-%m")
    abertas = sorted(c for c in com_plano if c < atual and c not in fechadas)
    return abertas[0] if abertas else atual


def versao_do_mes(mes: dict) -> str:
    """Assinatura de `repositorio.ler_mes`: muda se alguém mexer em plano, equipe, ajuste ou fechamento."""
    return json.dumps([
        sorted([a["unidade"], a["funcao"], str(a["atualizado_em"])] for a in mes["ativacoes"]),
        str(mes["equipe_em"]), sorted(str(a["id"]) for a in mes["ajustes"]),
        sorted([f["versao"], f["status"]] for f in mes["fechamentos"])], ensure_ascii=False)


def assinatura_da_folha(linhas: list, avisos: list) -> str:
    """O que a pessoa conferiu na tela: valores, um a um, e avisos."""
    return json.dumps([[[l["vendedor_id"], l["unidade"], l["venda"], l["total"]] for l in linhas], avisos],
                      ensure_ascii=False)


def _r(v) -> str:
    return f"R$ {_br(v)}"


def pendencias(competencia: str, linhas: list, sobras: list, suspeitas: dict, em_aberto: dict,
               estranhos: list, lojas: list, agora: datetime, lido_em: datetime) -> list:
    """
    [{"tipo", "texto"}], as que bloqueiam primeiro. `agora` e `lido_em` na hora da loja.
    `suspeitas`/`em_aberto` = {"pedidos", "valor"}; `estranhos` = nº dos pedidos sem peça ou negativos.
    """
    out = []

    def add(tipo, texto):
        out.append({"tipo": tipo, "texto": texto})

    virada = fim_do_mes(competencia)
    if agora < virada:
        add(BLOQUEIA, f"O mês ainda não acabou: dá para fechar a partir de {virada:%d/%m}.")
    elif lido_em < virada + ATRASO_ESPELHO:
        add(BLOQUEIA, "As vendas na tela foram lidas antes de o mês terminar de chegar do Bling. "
                      f"Recarregue depois de {virada + ATRASO_ESPELHO:%d/%m às %H:%M}.")
    if not linhas:
        add(BLOQUEIA, "Não há ninguém na equipe deste mês.")
    for (unidade, funcao) in sorted({(l["unidade"], l["funcao"]) for l in linhas if l["sem_plano"]}):
        add(BLOQUEIA, f"Falta o plano de {planos.FUNCOES[funcao].lower()} em {unidade}.")
    sem_cargo = [l["nome"] for l in linhas if not l["sem_plano"] and l["funcao"] == planos.VENDEDOR
                 and l.get("cargo_ok") is False]
    if sem_cargo:
        add(BLOQUEIA, f"Sem cargo que exista no plano: {', '.join(sem_cargo)}.")
    sem_meta = sorted({l["unidade"] for l in linhas if l["funcao"] != planos.AVULSO and (not l["metas"] or l["origem_meta"] == "estimada")})
    if sem_meta:
        add(BLOQUEIA, f"Falta a meta do mês em {' e '.join(sem_meta)}.")
    for l in linhas:
        if l["total"] < 0:
            add(BLOQUEIA, f"{l['nome']} ficaria com {_r(l['total'])}: o desconto é maior que o prêmio.")

    for loja in lojas:
        if not any(l["funcao"] == planos.SUPERVISOR and l["unidade"] == loja for l in linhas):
            add(AVISA, f"{loja} está sem supervisor neste mês.")
    if suspeitas.get("pedidos"):
        add(AVISA, f"{suspeitas['pedidos']} vendas a conferir no Daily ({_r(suspeitas['valor'])}): "
                   "podem mudar de loja ou de vendedor.")
    for l in linhas:
        if l["inicio_suspeito"]:
            add(AVISA, f"{l['nome']} só começou a vender em {_dia(l['inicio_suspeito'])} e está sem data de "
                       "entrada: a meta e o bônus contam o mês inteiro.")
        if l["fim_suspeito"]:
            quando = l["fim_suspeito"]
            quando = "não vendeu no mês" if quando == "sem vendas" else f"não vende desde {_dia(quando)}"
            add(AVISA, f"{l['nome']} {quando} e está sem data de saída.")
        if l["janela_cadastro"]:
            add(AVISA, f"{l['nome']} trabalhou do {l['janela_cadastro']} em Configurações, mas aqui recebe como "
                       "supervisor por mais dias. Confira em Equipe.")
    for s in sobras:
        quem = f" ({s['quem']})" if s["quem"] else ""
        add(AVISA, f"{s['motivo']}{quem}: {s['pedidos']} venda(s), {_r(s['valor'])}, sem prêmio de vendedor.")
    if em_aberto.get("pedidos"):
        add(AVISA, f"{em_aberto['pedidos']} pedidos do mês ainda em aberto no Bling ({_r(em_aberto['valor'])}): "
                   "se o mês fechar antes de serem atendidos, não entram em mês nenhum (só por ajuste).")
    if estranhos:
        add(AVISA, f"{len(estranhos)} venda(s) sem peças ou com valor negativo, que descontam de quem vendeu: "
                   f"pedido {', '.join(estranhos)}.")
    return sorted(out, key=lambda p: p["tipo"] != BLOQUEIA)


def _dia(iso: str) -> str:
    return f"{iso[8:10]}/{iso[5:7]}"


def marcar_cargos(linhas: list, ativacoes: list) -> list:
    """Acrescenta `cargo_ok`: o cargo do vendedor tem percentual no plano dele?"""
    cargos = {(a["unidade"], a["funcao"]): planos.cargos_do_plano(a["regras"]) for a in ativacoes}
    return [{**l, "cargo_ok": l["funcao"] != planos.VENDEDOR
             or l["cargo"] in cargos.get((l["unidade"], l["funcao"]), ())} for l in linhas]


def foto(competencia: str, ativacoes: list, equipe: dict, config: dict, avisos: list) -> dict:
    """Tudo o que decidiu os valores, para explicar o pagamento anos depois."""
    daily = config["daily"]
    return {
        "planos": [{k: a[k] for k in ("unidade", "funcao", "nome", "regras")} for a in ativacoes],
        "equipe": equipe,
        "metas_loja": {l["nome"]: metas.metas_da_loja(config, l["nome"], competencia)
                       for l in config["depositos"]["lojas"]},
        "vendedores": metas.atribuicao_vendedores(config, competencia),
        "niveis_vendedor": metas.niveis_vendedor(config),
        "loja_trocada_conta_na_meta": bool((daily.get("loja_trocada") or {}).get("conta_na_meta")),
        "avisos_aceitos": avisos,
    }


def resumo(linhas: list) -> dict:
    """KPIs. `venda` = a das lojas (a do supervisor já contém a dos vendedores dele)."""
    vend = [l for l in linhas if l["funcao"] != planos.SUPERVISOR]
    sup = [l for l in linhas if l["funcao"] == planos.SUPERVISOR]
    return {"total": total(linhas), "vendedores": total(vend), "supervisores": total(sup), "pessoas": len(linhas)}
