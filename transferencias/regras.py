"""
regras.py — Regras PURAS das transferências entre depósitos.

Estados, montagem dos itens a partir da fila da Logística, leitura do que foi
editado e a RESERVA: o que já está numa transferência não pode ser sugerido de
novo. Sem streamlit nem Supabase.
"""

import pandas as pd

from pedidos import grade

RASCUNHO = "RASCUNHO"
EM_SEPARACAO = "EM_SEPARACAO"
SEPARADA = "SEPARADA"
LANCANDO = "LANCANDO"
FINALIZADA = "FINALIZADA"
CANCELADA = "CANCELADA"

ABERTAS = (RASCUNHO, EM_SEPARACAO, SEPARADA, LANCANDO)
ROTULOS = {RASCUNHO: "Rascunho", EM_SEPARACAO: "Em separação", SEPARADA: "Separada",
           LANCANDO: "Lançando no Bling", FINALIZADA: "Finalizada", CANCELADA: "Cancelada"}

TRANSICOES = {
    RASCUNHO: {EM_SEPARACAO, CANCELADA},
    EM_SEPARACAO: {SEPARADA, RASCUNHO, CANCELADA},
    SEPARADA: {EM_SEPARACAO, LANCANDO, CANCELADA},
    LANCANDO: {SEPARADA, FINALIZADA},      # SEPARADA só se nada foi enviado (trigger)
    FINALIZADA: set(),          # movimentou o Bling: só com transferência de volta
    CANCELADA: set(),
}

# Tipos. AJUSTE e PERDA nascem da decisão sobre uma divergência.
REPOSICAO, RECOLHIMENTO, AVULSA, AJUSTE, PERDA = "REPOSICAO", "RECOLHIMENTO", "AVULSA", "AJUSTE", "PERDA"
DE_DIVERGENCIA = (AJUSTE, PERDA)
RECEBER, RECEBIDA, NAO_SE_APLICA = "PENDENTE", "RECEBIDA", "NAO_SE_APLICA"

# Depósito do Bling para onde vai a peça com defeito
DEPOSITO_DEFEITO = {"nome": "Peças com defeito", "deposito_id": "14887519769"}

# Os dois lançamentos de cada SKU no Bling, nesta ordem
PERNAS = ("saida", "entrada")
PENDENTE, ENVIANDO, FEITA = "PENDENTE", "ENVIANDO", "FEITA"
# ENVIANDO há menos que isto = outra tela pode estar no meio do envio agora
ENVIO_EM_CURSO = pd.Timedelta(minutes=2)

# Depois de finalizada, a peça só aparece no destino quando a pipeline (de hora em
# hora) atualiza o espelho. Até lá a reserva continua valendo, com esta folga.
ATRASO_ESPELHO = pd.Timedelta(minutes=90)

COLS_ITEM = ["id_produto_bling", "sku", "produto", "modelo", "tamanho", "colegio",
             "origem_item", "quantidade_sugerida", "quantidade_pedida", "estoque_origem"]


def pode_transicionar(de: str, para: str) -> bool:
    return para in TRANSICOES.get(de, set())


def codigo(numero) -> str:
    """12 → "T-0012" (como sai no papel e na observação do Bling)."""
    return f"T-{int(numero):04d}"


def descrever_calculo(dias: int, entrega: int = 0, encher: bool = False) -> str:
    """O que foi pensado no envio, gravado em `modo`: "Cobertura de 15 dias + 2 de entrega"."""
    prazo = f"{int(dias)} dia{'s' if int(dias) != 1 else ''}" + (f" + {int(entrega)} de entrega" if entrega else "")
    return f"Encher a loja (mínimo de {prazo})" if encher else f"Cobertura de {prazo}"


def descrever_recolhimento(horizonte: int) -> str:
    return f"Sobra acima de uma alta inteira e de {int(horizonte)} dias de venda"


def calculo(transferencia: dict) -> str:
    """Como as quantidades foram definidas, para a tela. Sem registro, diz que não há."""
    if transferencia.get("modo"):
        return str(transferencia["modo"])
    tipo = transferencia.get("tipo") or REPOSICAO
    return {AVULSA: "Manual", AJUSTE: "Divergência", PERDA: "Divergência"}.get(tipo, "Não registrado")


def itens_da_fila(fila: pd.DataFrame, campo: str = "Separar", estoque: str = "EstoqueCentral") -> list:
    """
    Linhas de UMA loja da fila da Logística com `campo` > 0 → itens a gravar.
    Reposição: `Separar`, do estoque do CD. Recolhimento: `Excesso`, do estoque da loja.
    """
    return [{
        "id_produto_bling": str(l["ID_produto"]), "sku": str(l["SKU"]),
        "produto": str(l["Produto"]), "modelo": str(l["Modelo"]),
        "tamanho": str(l["Tamanho"]), "colegio": str(l["Colegio"] or ""),
        "origem_item": "SUGESTAO", "quantidade_sugerida": int(l[campo]),
        "quantidade_pedida": int(l[campo]), "estoque_origem": int(l[estoque]),
    } for l in fila[fila[campo] > 0].to_dict("records")]


def quantidade_efetiva(item: dict) -> int:
    """O que sai de fato: a separada, ou a pedida enquanto não foi conferida."""
    sep = item.get("quantidade_separada")
    return int(item["quantidade_pedida"] if sep is None or pd.isna(sep) else sep)


def alteracoes(itens: list, editados: list, campo: str) -> dict:
    """
    {id do item: novo valor} só do que mudou em `campo`. A volta é pelo `id`,
    nunca pela posição. Célula vazia = zero (não vai / não achou).
    """
    atual = {i["id"]: i.get(campo) for i in itens}
    saida = {}
    for linha in editados:
        valor = linha.get(campo)
        valor = 0 if valor is None or pd.isna(valor) else int(valor)
        if valor < 0:
            raise ValueError("Quantidade não pode ser negativa.")
        antes = atual[linha["id"]]
        if antes is None or pd.isna(antes) or int(antes) != valor:
            saida[linha["id"]] = valor
    return saida


def ordenar(itens: list) -> list:
    """Ordem do papel: Colégio → Modelo → tamanho da grade."""
    return sorted(itens, key=lambda i: (i["colegio"], i["modelo"], grade.chave_tamanho(i["tamanho"])))


def diferencas(itens: list) -> list:
    """Itens que saíram com quantidade diferente da pedida."""
    return [i for i in itens if quantidade_efetiva(i) != int(i["quantidade_pedida"])]


def reserva_vale(transferencia: dict, lido_em) -> bool:
    """
    A transferência ainda precisa ser descontada do estoque lido em `lido_em` (UTC)?
    Aberta: sempre. Finalizada: até o espelho ter tido tempo de receber o movimento.
    """
    if transferencia["status"] in ABERTAS:
        return True
    if transferencia["status"] != FINALIZADA or not transferencia.get("finalizada_em"):
        return False
    return pd.Timestamp(lido_em) < pd.Timestamp(transferencia["finalizada_em"]) + ATRASO_ESPELHO


def movimentos(transferencias: list, itens: list, lido_em) -> tuple:
    """
    ({(id_produto, deposito): peças saindo}, {idem: peças chegando}, {idem: peças a sair})
    das transferências que o estoque lido ainda não reflete. A 3ª é a parte da 1ª que
    ainda está NA PRATELEIRA da origem: reservada, mas ocupando espaço até o carro sair.
    """
    validas = {t["id"]: t for t in transferencias if reserva_vale(t, lido_em)}
    saindo, chegando, a_sair = {}, {}, {}
    for i in itens:
        t = validas.get(i["transferencia_id"])
        qtd = quantidade_efetiva(i) if t else 0
        if qtd <= 0:
            continue
        idp = str(i["id_produto_bling"])
        lados = [(saindo, t["origem_deposito_id"]), (chegando, t["destino_deposito_id"])]
        if t["status"] in (RASCUNHO, EM_SEPARACAO, SEPARADA):
            lados.append((a_sair, t["origem_deposito_id"]))
        for alvo, dep in lados:
            alvo[idp, str(dep)] = alvo.get((idp, str(dep)), 0) + qtd
    return saindo, chegando, a_sair


def para_impressao(transferencia: dict, itens: list) -> pd.DataFrame:
    """Itens no formato que `relatorio_separacao.montar_html` recebe."""
    return pd.DataFrame([{
        "Loja": transferencia["destino"], "Colegio": i["colegio"], "Modelo": i["modelo"],
        "Tamanho": i["tamanho"], "Produto": i["produto"], "Separar": quantidade_efetiva(i),
        "EstoqueCentral": int(i["estoque_origem"] or 0),
    } for i in itens], columns=["Loja", "Colegio", "Modelo", "Tamanho", "Produto", "Separar",
                                "EstoqueCentral"])


# =================================================================
# LANÇAMENTO NO BLING
# =================================================================
def perna_estado(item: dict, perna: str) -> str:
    return item.get(f"{perna}_estado") or PENDENTE


def pernas(transferencia: dict) -> tuple:
    """Lançamentos por SKU: a perda só sai."""
    return PERNAS[:1] if transferencia.get("tipo") == PERDA else PERNAS


def a_lancar(transferencia: dict, itens: list) -> list:
    """Itens que vão ao Bling e ainda não têm o último lançamento feito."""
    ultima = pernas(transferencia)[-1]
    return [i for i in itens if quantidade_efetiva(i) > 0 and perna_estado(i, ultima) != FEITA]


def nada_enviado(itens: list) -> bool:
    return all(perna_estado(i, "saida") == PENDENTE for i in itens)


def perna_incerta(item: dict) -> str:
    """A perna que ficou sem resposta do Bling ("saida"/"entrada"), ou ""."""
    return next((p for p in PERNAS if perna_estado(item, p) == ENVIANDO), "")


def envio_em_curso(item: dict, agora) -> bool:
    """
    O ENVIANDO é tão recente que pode ser outra tela trabalhando agora. Com erro
    anotado não é: quem enviou já desistiu de esperar a resposta.
    """
    if item.get("lancamento_erro"):
        return False
    perna = perna_incerta(item)
    quando = item.get(f"{perna}_em") if perna else None
    return bool(quando) and pd.Timestamp(agora) - pd.Timestamp(quando) < ENVIO_EM_CURSO


def faltas_de_saldo(transferencia: dict, itens: list, saldos: dict) -> list:
    """
    SKUs cuja saída deixaria a origem negativa no Bling. `saldos` =
    {id_produto: {deposito: saldo}}; produto que o Bling não devolveu conta como 0.
    """
    dep, faltas = str(transferencia["origem_deposito_id"]), []
    for i in a_lancar(transferencia, itens):
        saldo = saldos.get(str(i["id_produto_bling"]), {}).get(dep, 0)
        if perna_estado(i, "saida") == PENDENTE and saldo < quantidade_efetiva(i):
            faltas.append({"sku": i["sku"], "produto": i["produto"], "saldo": int(saldo),
                           "sai": quantidade_efetiva(i)})
    return faltas


# =================================================================
# RECEBIMENTO E DIVERGÊNCIAS (gestão interna: o Bling já foi movimentado)
# =================================================================
FALTOU, SOBROU, DEFEITO = "FALTOU", "SOBROU", "DEFEITO"
ROTULOS_MOTIVO = {FALTOU: "Faltou", SOBROU: "Veio a mais", DEFEITO: "Com defeito"}

# Decisões possíveis para cada motivo (a 1ª é a mais comum)
FICOU, BAIXAR, CONFIRMAR, SEPARAR_DEFEITO, CONTAGEM = (
    "FICOU", "BAIXAR", "CONFIRMAR", "SEPARAR_DEFEITO", "CONTAGEM")
RESOLUCOES = {FALTOU: (FICOU, BAIXAR, CONTAGEM), SOBROU: (CONFIRMAR, CONTAGEM),
              DEFEITO: (SEPARAR_DEFEITO, CONTAGEM)}
SO_GESTOR = (BAIXAR,)                 # dar por perdida: admin e supervisor


def observacao(t: dict, quem: str) -> str:
    """Texto do lançamento no Bling: "Transferência T-0012: CD → Natal (Diogo)". `quem`: nome ou e-mail."""
    partes = str(quem or "").split("@")[0].replace(".", " ").split()
    o_que = "Venda na loja errada, ajuste" if de_venda(t) else "Transferência"
    return (f"{o_que} {codigo(t['numero'])}: {t['origem']} → {t['destino']}"
            + (f" ({partes[0].capitalize()})" if partes else ""))


def de_venda(t: dict) -> bool:
    """Ajuste nascido do Daily (venda na loja errada): o de divergência tem `vinculo_id`."""
    return t.get("tipo") == AJUSTE and not t.get("vinculo_id")


def proximo_passo(t: dict) -> str:
    """Quem precisa agir agora, em poucas palavras ("" = ninguém)."""
    if espera_recebimento(t):
        return f"{t['destino']} confirma que recebeu"
    recolhe = t.get("tipo") == RECOLHIMENTO
    ajuste_ = t.get("tipo") in DE_DIVERGENCIA
    return {RASCUNHO: f"{t['origem']} conta e separa" if recolhe else "Supervisor aprova",
            EM_SEPARACAO: f"{t['origem']} conta e separa" if recolhe else f"{t['origem']} separa e confere",
            SEPARADA: "Lançar no Bling" if ajuste_ else f"{t['origem']} avisa quando o carro sair",
            LANCANDO: "Concluir o lançamento no Bling"}.get(t["status"], "")


def etapas(t: dict) -> list:
    """[(nome, "feita"|"atual"|"depois")] da trilha. Ajuste só tem o lançamento."""
    if t["status"] == CANCELADA:
        return []
    nomes = (["Lançar no Bling"] if t.get("tipo") in DE_DIVERGENCIA else
             ["Lista pronta" if t.get("tipo") == RECOLHIMENTO else "Aprovar",
              "Contar e separar" if t.get("tipo") == RECOLHIMENTO else "Separar e conferir",
              "Carro saiu", f"{t['destino']} recebe"])
    if t["status"] == FINALIZADA:
        atual = len(nomes) - 1 if espera_recebimento(t) else len(nomes)
    elif len(nomes) == 1:
        atual = 0
    else:
        atual = {RASCUNHO: 0, EM_SEPARACAO: 1}.get(t["status"], 2)
    return [(n, "feita" if i < atual else "atual" if i == atual else "depois") for i, n in enumerate(nomes)]


# =================================================================
# QUEM FAZ O QUÊ — `local` vazio = a pessoa age em todos os locais
# =================================================================
def visivel(t: dict, role: str, local: str = "") -> bool:
    """O que cada um vê: o que sai do seu local ou chega nele. A loja não vê o envio antes de o carro sair."""
    if local and local not in (t["origem"], t["destino"]):
        return False
    if role != "loja":
        return True
    return espera_recebimento(t) or (
        t.get("tipo") == RECOLHIMENTO and t["status"] in ABERTAS and local in ("", t["origem"]))


def pode_aprovar(t: dict, role: str) -> bool:
    """Tirar do rascunho: o envio é do supervisor; o recolhimento é da própria loja, que conta."""
    return t.get("tipo") == RECOLHIMENTO or role in ("admin", "supervisor")


def pode_receber(t: dict, local: str = "") -> bool:
    return not local or local == t["destino"]


def pode_despachar(t: dict, local: str = "") -> bool:
    """Separar e avisar a saída: quem está na origem. Ajuste de divergência não tem carro."""
    return not local or local == t["origem"] or t.get("tipo") in DE_DIVERGENCIA


def atrasada(t: dict, agora) -> bool:
    """Parada há mais de um dia na mesma etapa (domingo não conta)."""
    desde, agora = pd.Timestamp(t["atualizado_em"]), pd.Timestamp(agora)
    domingos = sum(d.dayofweek == 6 for d in pd.date_range(desde.normalize(), agora.normalize(), freq="D"))
    return agora - desde > pd.Timedelta(days=1 + domingos)


def parada_ha(t: dict, agora) -> str:
    """Tempo desde a última mudança de etapa: "12 min", "3 h", "2 dias"."""
    minutos = max(0, int((pd.Timestamp(agora) - pd.Timestamp(t["atualizado_em"])).total_seconds() // 60))
    if minutos < 60:
        return f"{minutos} min"
    if minutos < 48 * 60:
        return f"{minutos // 60} h"
    return f"{minutos // 1440} dias"


def espera_recebimento(t: dict) -> bool:
    return t["status"] == FINALIZADA and t.get("recebimento") == RECEBER


def divergencias(itens: list, linhas: list, extras: list = ()) -> list:
    """
    O que a loja digitou → pendências. `linhas` = [{id, recebida, defeito}];
    `extras` = produtos fora da lista, já com `quantidade`. Tamanho trocado é um
    FALTOU (o esperado) mais um SOBROU (o que veio): cada um se resolve sozinho.
    """
    por_id, saida = {i["id"]: i for i in itens}, []

    def _anotar(item, motivo, qtd):
        saida.append({**{c: item[c] for c in ("id_produto_bling", "sku", "produto", "modelo",
                                              "tamanho", "colegio")},
                      "motivo": motivo, "quantidade": int(qtd)})

    for l in linhas:
        item = por_id[l["id"]]
        recebida, defeito = (0 if v is None or pd.isna(v) else int(v)
                             for v in (l.get("recebida"), l.get("defeito")))
        if recebida < 0 or defeito < 0:
            raise ValueError("Quantidade não pode ser negativa.")
        if defeito > recebida:
            raise ValueError(f"{item['sku']}: {defeito} com defeito, mas só {recebida} chegaram. "
                             "Conte a peça com defeito também em Chegou.")
        dif = recebida - quantidade_efetiva(item)
        if dif:
            _anotar(item, SOBROU if dif > 0 else FALTOU, abs(dif))
        if defeito:
            _anotar(item, DEFEITO, defeito)
    for e in extras:
        _anotar(e, SOBROU, e["quantidade"])
    return saida


def rotulo_resolucao(resolucao: str, t: dict) -> str:
    return {
        FICOU: f"Não saiu de {t['origem']}: devolver no Bling",
        BAIXAR: "Perda: dar baixa no Bling",
        CONFIRMAR: "Veio mesmo a mais: transferir a sobra",
        SEPARAR_DEFEITO: f"Mover para {DEPOSITO_DEFEITO['nome']}",
        CONTAGEM: "Contagem errada: nada a fazer no Bling",
    }[resolucao]


def resolucoes_permitidas(motivo: str, role: str) -> list:
    return [x for x in RESOLUCOES[motivo] if x not in SO_GESTOR or role in ("admin", "supervisor")]


def ajuste(t: dict, resolucao: str):
    """(origem, destino, tipo) do ajuste que a decisão exige no Bling, ou None."""
    ori = {"nome": t["origem"], "deposito_id": t["origem_deposito_id"]}
    des = {"nome": t["destino"], "deposito_id": t["destino_deposito_id"]}
    return {FICOU: (des, ori, AJUSTE), CONFIRMAR: (ori, des, AJUSTE),
            SEPARAR_DEFEITO: (des, DEPOSITO_DEFEITO, AJUSTE),
            BAIXAR: (des, {"nome": "Perda", "deposito_id": ""}, PERDA)}.get(resolucao)
