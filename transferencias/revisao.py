"""
revisao.py — Revisão de estoque: o que contar, a contagem e a correção no Bling.

A lista do que contar é CALCULADA (transferências e saldos negativos), nunca gravada:
não há como esquecer de lançar uma divergência nela. Só a contagem é gravada, com o
saldo do Bling lido na mesma hora; o que vai ao Bling é a DIFERENÇA entre os dois
(entrada ou saída), nunca o balanço, que apagaria as vendas feitas depois da contagem.
"""

import time

import pandas as pd

from etl.metas import FUSO_LOJA
from pedidos import grade
from pedidos.integracoes import bling_estoque as be
from pedidos.integracoes import oauth
from transferencias import regras
from transferencias.lancador import LancamentoParado

CONTADA, ENVIANDO, FEITA, DESCARTADA = "CONTADA", "ENVIANDO", "FEITA", "DESCARTADA"
VIVAS = (CONTADA, ENVIANDO)
IDENTIDADE = ("id_produto_bling", "sku", "produto", "modelo", "tamanho", "colegio")
_JA_SEPAROU = (regras.SEPARADA, regras.LANCANDO, regras.FINALIZADA)


def chave(deposito_id, id_produto) -> tuple:
    return str(deposito_id), str(id_produto)


def _contadas(contagens: list) -> tuple:
    """({chaves com contagem viva}, {chave: quando a última contagem encerrada foi feita})."""
    vivas, feitas = set(), {}
    for c in contagens:
        k = chave(c["deposito_id"], c["id_produto_bling"])
        if c["status"] in VIVAS:
            vivas.add(k)
        elif c["status"] == FEITA:
            quando = pd.Timestamp(c["criado_em"])
            feitas[k] = max(quando, feitas.get(k, quando))
    return vivas, feitas


def a_contar(transferencias: list, itens: list, pendencias: list, contagens: list) -> list:
    """
    Uma linha por local × produto que alguma transferência pôs em dúvida:
      - a origem separou MENOS que o pedido (a peça pode não existir);
      - houve divergência no recebimento, já decidida e com o ajuste já lançado.
    Sai da lista quando há contagem viva ou uma encerrada DEPOIS do fato.
    """
    por_id = {t["id"]: t for t in transferencias}
    vivas, feitas = _contadas(contagens)
    saida = {}

    def _anotar(t, item, quando, texto, faltou=0):
        k = chave(t["origem_deposito_id"], item["id_produto_bling"])
        if k in vivas or (k in feitas and feitas[k] >= pd.Timestamp(quando)):
            return
        linha = saida.setdefault(k, {**{c: item.get(c) or "" for c in IDENTIDADE}, "id": "|".join(k),
                                     "deposito_id": k[0], "local": t["origem"], "motivos": [], "faltou": 0})
        linha["motivos"].append(texto)
        linha["faltou"] += faltou

    for i in itens:
        t = por_id.get(i["transferencia_id"])
        if not t or t["status"] not in _JA_SEPAROU or t.get("tipo") in regras.DE_DIVERGENCIA:
            continue
        pedida, saiu = int(i["quantidade_pedida"]), regras.quantidade_efetiva(i)
        if saiu < pedida:
            _anotar(t, i, t.get("separada_em") or t["atualizado_em"],
                    f"{regras.codigo(t['numero'])}: pediu {pedida}, achou {saiu}", pedida - saiu)
    for p in pendencias:
        t, aj = por_id.get(p["transferencia_id"]), p.get("ajuste_id")
        if not t or p["status"] != "RESOLVIDA":
            continue
        if aj and (por_id.get(aj) or {}).get("status") != regras.FINALIZADA:
            continue                                      # o ajuste ainda vai mexer neste saldo
        _anotar(t, p, p["resolvida_em"], f"{regras.codigo(t['numero'])}: "
                f"{regras.ROTULOS_MOTIVO[p['motivo']].lower()} {p['quantidade']} no recebimento")
    return ordenar([{**l, "motivo": " · ".join(l.pop("motivos"))} for l in saida.values()])


def ordenar(linhas: list) -> list:
    """Ordem da folha impressa: Colégio → Modelo → tamanho."""
    return sorted(linhas, key=lambda l: (l["colegio"], l["modelo"], grade.chave_tamanho(l["tamanho"])))


def negativos(estoque: pd.DataFrame, catalogo: pd.DataFrame, deposito_id: str, local: str,
              contagens: list, lido_em) -> list:
    """Saldos negativos do local. Corrigido há pouco não volta enquanto o espelho não atualiza."""
    vivas, feitas = _contadas(contagens)
    est = estoque[(estoque["ID_deposito"].astype(str) == str(deposito_id)) & (estoque["saldoFisico"] < 0)]
    saldo = dict(zip(est["ID_produto"].astype(str), est["saldoFisico"]))
    saida = []
    for l in catalogo.to_dict("records"):
        idp = str(l["id_produto_bling"])
        k = chave(deposito_id, idp)
        if idp not in saldo or k in vivas or (
                k in feitas and feitas[k] > pd.Timestamp(lido_em) - regras.ATRASO_ESPELHO):
            continue
        saida.append({"id": "|".join(k), "id_produto_bling": idp, "sku": l["sku"], "produto": l["produto"],
                      "modelo": l["familia"], "tamanho": l["tamanho_grade"], "colegio": l["colegio"],
                      "deposito_id": k[0], "local": local, "faltou": 0,
                      "motivo": f"Bling negativo: {int(saldo[idp])}"})
    return ordenar(saida)


def em_movimento(deposito_id: str, abertas: list, itens: list, pendencias: list) -> tuple:
    """
    ({produto: por que não dá para contar agora}, {produto: peças separadas}).
    Separadas = fora do nicho e ainda no saldo do Bling (o carro não saiu): somam à
    contagem. Bloqueia quando não dá para saber de que lado a peça está.
    """
    dep, por_id = str(deposito_id), {t["id"]: t for t in abertas}
    bloqueio, separadas = {}, {}
    for i in itens:
        t, idp = por_id.get(i["transferencia_id"]), str(i["id_produto_bling"])
        if not t or not regras.quantidade_efetiva(i):
            continue
        sai, chega = str(t["origem_deposito_id"]) == dep, str(t["destino_deposito_id"]) == dep
        if not (sai or chega):
            continue
        cod = regras.codigo(t["numero"])
        if t["status"] == regras.LANCANDO:
            bloqueio[idp] = f"{cod} está sendo lançada no Bling"
        elif t.get("tipo") in regras.DE_DIVERGENCIA and t["status"] in regras.ABERTAS:
            bloqueio[idp] = f"o ajuste {cod} ainda não foi lançado"
        elif sai and t["status"] == regras.EM_SEPARACAO:
            bloqueio[idp] = f"{cod} está em separação"
        elif chega and regras.espera_recebimento(t):
            bloqueio[idp] = f"{cod} ainda não foi recebida"
        elif sai and t["status"] == regras.SEPARADA:
            separadas[idp] = separadas.get(idp, 0) + regras.quantidade_efetiva(i)
    for p in pendencias:
        if p["status"] == "ABERTA":
            bloqueio[str(p["id_produto_bling"])] = "há divergência de recebimento sem decisão"
    return bloqueio, separadas


def movimento_agora(repo, deposito_id: str) -> tuple:
    """`em_movimento` com o que está aberto no banco neste instante."""
    abertas = [t for t in repo.listar() if t["status"] in regras.ABERTAS or regras.espera_recebimento(t)]
    return em_movimento(deposito_id, abertas, repo.listar_itens([t["id"] for t in abertas]), repo.listar_pendencias())


def contados_desde(contagens: list, desde, depositos) -> dict:
    """
    {produto: data da última contagem} nos `depositos` a partir de `desde`. Quem corrige
    venda antiga pergunta aqui: a contagem já acertou o saldo, corrigir de novo erraria.
    """
    depositos, saida = {str(d) for d in depositos}, {}
    corte = pd.Timestamp(desde)
    corte = corte.tz_localize(FUSO_LOJA) if corte.tzinfo is None else corte
    for c in contagens or []:
        quando = pd.Timestamp(c["criado_em"]).tz_convert(FUSO_LOJA)
        if c["status"] != DESCARTADA and str(c["deposito_id"]) in depositos and quando >= corte:
            idp = str(c["id_produto_bling"])
            saida[idp] = max(quando, saida.get(idp, quando))
    return saida


def registrar(repo, repo_int, linhas: list, contados: dict, usuario: str, http=None, dormir=time.sleep) -> dict:
    """
    Grava as contagens com o saldo do Bling DESTE momento. `contados` = {id da linha: peças}.
    → {"gravadas", "bateram", "recusadas": [(sku, motivo)]}. Bateu = encerra sem lançar.
    """
    linhas = [l for l in linhas if l["id"] in contados]
    if any(int(contados[l["id"]]) < 0 for l in linhas):
        raise ValueError("Quantidade não pode ser negativa.")
    if not linhas:
        return {"gravadas": 0, "bateram": 0, "recusadas": []}
    dep = linhas[0]["deposito_id"]
    bloqueio, separadas = movimento_agora(repo, dep)
    token = oauth.obter_access_token("bling", repo_int, http)
    saldos = be.consultar_saldos(token, [l["id_produto_bling"] for l in linhas], http, dormir)
    novas, recusadas, bateram = [], [], 0
    for l in linhas:
        idp = str(l["id_produto_bling"])
        motivo = bloqueio.get(idp) or (None if idp in saldos else "o Bling não devolveu o saldo")
        if motivo:
            recusadas.append((l["sku"], motivo))
            continue
        nova = {**{c: l[c] for c in IDENTIDADE}, "deposito_id": dep, "local": l["local"], "motivo": l["motivo"],
                "contado": int(contados[l["id"]]), "separadas": separadas.get(idp, 0),
                "saldo_bling": int(saldos[idp].get(dep, 0)), "criado_por": usuario}
        bateu = nova["contado"] + nova["separadas"] == nova["saldo_bling"]
        bateram += bateu
        novas.append({**nova, "status": FEITA if bateu else CONTADA, "resolvido_por": usuario if bateu else None})
    if novas:
        repo.gravar_contagens(novas)
    return {"gravadas": len(novas), "bateram": bateram, "recusadas": recusadas}


def pode_corrigir(role: str) -> bool:
    return role in ("admin", "supervisor")


def observacao(c: dict, quem: str) -> str:
    primeiro = str(quem or "").split("@")[0].replace(".", " ").split()
    return (f"Revisão de estoque {c['local']}: contado {c['contado'] + c['separadas']}, Bling {c['saldo_bling']}"
            + (f" ({primeiro[0].capitalize()})" if primeiro else ""))


def corrigir(repo, repo_int, contagens: list, usuario: str, nome: str = "", http=None, progresso=None,
             dormir=time.sleep) -> dict:
    """
    Lança a diferença de cada contagem. Reclama no banco ANTES de enviar e nunca
    reenvia o que ficou sem resposta. → {"feitas", "recusadas", "duvidas"}.
    """
    token = oauth.obter_access_token("bling", repo_int, http)
    res = {"feitas": 0, "recusadas": 0, "duvidas": 0}
    for n, c in enumerate(contagens):
        if progresso:
            progresso(n, len(contagens), c)
        dif = int(c["contado"]) + int(c["separadas"]) - int(c["saldo_bling"])
        payload = be.montar_lancamento(c["id_produto_bling"], c["deposito_id"], "E" if dif > 0 else "S",
                                       abs(dif), observacao(c, nome or usuario))
        if not repo.mudar_contagem(c["id"], CONTADA, ENVIANDO, usuario):
            continue                                      # outra tela pegou ou descartou
        try:
            lancamento_id = be.lancar(token, payload, http, dormir)
        except be.LancamentoRecusado as exc:
            repo.mudar_contagem(c["id"], ENVIANDO, CONTADA, usuario, erro=str(exc))
            res["recusadas"] += 1
        except be.BlingIndisponivel as exc:
            repo.mudar_contagem(c["id"], ENVIANDO, CONTADA, usuario)
            raise LancamentoParado(str(exc)) from exc
        except be.LancamentoIncerto as exc:
            repo.mudar_contagem(c["id"], ENVIANDO, ENVIANDO, usuario, erro=str(exc))
            res["duvidas"] += 1
            if res["duvidas"] >= 3:
                raise LancamentoParado("O Bling não está respondendo.") from exc
        else:
            if not repo.mudar_contagem(c["id"], ENVIANDO, FEITA, usuario, lancamento_id=lancamento_id):
                raise RuntimeError(f"O lançamento {lancamento_id} foi feito no Bling, mas não ficou gravado aqui.")
            res["feitas"] += 1
        dormir(be.INTERVALO_S)
    return res
