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
    EM_SEPARACAO: {SEPARADA, CANCELADA},
    SEPARADA: {EM_SEPARACAO, LANCANDO, CANCELADA},
    LANCANDO: {SEPARADA, FINALIZADA},      # SEPARADA só se nada foi enviado (trigger)
    FINALIZADA: set(),          # movimentou o Bling: só com transferência de volta
    CANCELADA: set(),
}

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


def itens_da_fila(fila: pd.DataFrame) -> list:
    """Linhas de UMA loja da fila da Logística (`Separar` > 0) → itens a gravar."""
    return [{
        "id_produto_bling": str(l["ID_produto"]), "sku": str(l["SKU"]),
        "produto": str(l["Produto"]), "modelo": str(l["Modelo"]),
        "tamanho": str(l["Tamanho"]), "colegio": str(l["Colegio"] or ""),
        "origem_item": "SUGESTAO", "quantidade_sugerida": int(l["Separar"]),
        "quantidade_pedida": int(l["Separar"]), "estoque_origem": int(l["EstoqueCentral"]),
    } for l in fila[fila["Separar"] > 0].to_dict("records")]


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
    ({(id_produto, deposito): peças saindo}, {(id_produto, deposito): peças chegando})
    das transferências que o estoque lido ainda não reflete.
    """
    validas = {t["id"]: t for t in transferencias if reserva_vale(t, lido_em)}
    saindo, chegando = {}, {}
    for i in itens:
        t = validas.get(i["transferencia_id"])
        qtd = quantidade_efetiva(i) if t else 0
        if qtd <= 0:
            continue
        idp = str(i["id_produto_bling"])
        for alvo, dep in ((saindo, t["origem_deposito_id"]), (chegando, t["destino_deposito_id"])):
            alvo[idp, str(dep)] = alvo.get((idp, str(dep)), 0) + qtd
    return saindo, chegando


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


def a_lancar(itens: list) -> list:
    """Itens que vão ao Bling e ainda não têm a entrada feita."""
    return [i for i in itens if quantidade_efetiva(i) > 0 and perna_estado(i, "entrada") != FEITA]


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
    for i in a_lancar(itens):
        saldo = saldos.get(str(i["id_produto_bling"]), {}).get(dep, 0)
        if perna_estado(i, "saida") == PENDENTE and saldo < quantidade_efetiva(i):
            faltas.append({"sku": i["sku"], "produto": i["produto"], "saldo": int(saldo),
                           "sai": quantidade_efetiva(i)})
    return faltas
