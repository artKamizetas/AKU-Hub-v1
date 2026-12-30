"""
bling_estoque.py — Saldos e lançamentos de estoque da API v3 do Bling.

A API NÃO tem transferência entre depósitos: só `POST /estoques`, um produto e um
depósito por chamada, que não é idempotente e não se apaga. Por isso a resposta é
classificada pelo que se pode afirmar sobre o lançamento:
  - LancamentoRecusado  o Bling respondeu "não" (4xx): com certeza NÃO lançou
  - BlingIndisponivel   nem chegou lá / sem acesso / limite: NÃO lançou, e insistir
                        nos próximos SKUs não adianta
  - LancamentoIncerto   sem resposta ou 5xx: PODE ter lançado. Nunca reenviar sozinho
"""

import time

import httpx

from pedidos.integracoes.bling import BASE, BlingFalhou, _erro_legivel, _headers, _http_default

LOTE_SALDOS = 100              # máximo por chamada com multiempresa ativo
INTERVALO_S = 0.4              # limite da CONTA: 3 por segundo, dividido com a pipeline e outros apps
_TENTATIVAS_429 = 8            # ~25 s de espera: com 4 (6 s) a T-0010 parou no meio
_NAO_ENVIADO = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


class LancamentoRecusado(BlingFalhou):
    """4xx: não lançou."""


class BlingIndisponivel(BlingFalhou):
    """Não lançou e os próximos também não vão."""


class LancamentoIncerto(BlingFalhou):
    """Pode ter lançado."""


def _com_429(chamar, dormir):
    """Repete SÓ em 429 (o Bling garante que não processou)."""
    for tentativa in range(_TENTATIVAS_429):
        resp = chamar()
        if resp.status_code != 429:
            return resp
        if tentativa < _TENTATIVAS_429 - 1:
            dormir(min(1 + tentativa, 5))
    return resp


def consultar_saldos(token: str, ids: list, http=None, dormir=time.sleep) -> dict:
    """{id_produto: {id_deposito: saldo físico}}, ao vivo. Sem filtro = traz zero e negativo."""
    http = http or _http_default()
    ids, saldos = [str(i) for i in ids], {}
    for n in range(0, len(ids), LOTE_SALDOS):
        if n:
            dormir(INTERVALO_S)
        lote = ids[n:n + LOTE_SALDOS]
        resp = _com_429(lambda: http.get(f"{BASE}/estoques/saldos", headers=_headers(token),
                                         params={"idsProdutos[]": lote}), dormir)
        if resp.status_code >= 300:
            raise BlingFalhou(_erro_legivel(resp))
        for p in (resp.json() or {}).get("data") or []:
            saldos[str(p["produto"]["id"])] = {
                str(d["id"]): d.get("saldoFisico") or 0 for d in p.get("depositos") or []}
    return saldos


def montar_lancamento(id_produto, id_deposito, operacao: str, quantidade: int, observacoes: str) -> dict:
    """Corpo do POST. Sem preço nem custo: transferir não é comprar."""
    if operacao not in ("E", "S"):              # "B" (balanço) SOBRESCREVE o saldo
        raise ValueError(operacao)
    if int(quantidade) <= 0:
        raise ValueError("Quantidade precisa ser positiva.")
    return {"produto": {"id": int(id_produto)}, "deposito": {"id": int(id_deposito)},
            "operacao": operacao, "quantidade": int(quantidade), "observacoes": observacoes}


def lancar(token: str, payload: dict, http=None, dormir=time.sleep) -> str:
    """POST /estoques → id do lançamento."""
    http = http or _http_default()
    try:
        resp = _com_429(lambda: http.post(f"{BASE}/estoques", headers=_headers(token), json=payload),
                        dormir)
    except _NAO_ENVIADO as exc:
        raise BlingIndisponivel(f"Não foi possível falar com o Bling: {exc}") from exc
    except httpx.HTTPError as exc:
        raise LancamentoIncerto(f"O Bling não respondeu: {exc or type(exc).__name__}") from exc
    if resp.status_code < 300:
        try:
            return str(((resp.json() or {}).get("data") or {}).get("id") or "sem id")
        except ValueError:
            return "sem id"
    if resp.status_code in (401, 403, 429):
        raise BlingIndisponivel(_erro_legivel(resp))
    if resp.status_code < 500:
        raise LancamentoRecusado(_erro_legivel(resp))
    raise LancamentoIncerto(_erro_legivel(resp))
