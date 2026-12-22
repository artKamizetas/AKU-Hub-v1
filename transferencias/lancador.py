"""
lancador.py — Lança a transferência no Bling: por SKU, a saída e depois a entrada.

Garantias:
  - Cada lançamento é "reclamado" no banco (PENDENTE → ENVIANDO, compare-and-swap)
    ANTES do envio. Duas telas abertas nunca enviam o mesmo.
  - Parou no meio (aba fechada, servidor reiniciado): `lancar` de novo continua de
    onde parou. O que ficou em ENVIANDO não é reenviado: vira pergunta na tela.
  - `progresso` só é chamado entre SKUs. O Streamlit interrompe o script nas chamadas
    de tela, então desenhar entre o envio e a gravação perderia a resposta.
"""

import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from pedidos.integracoes import bling_estoque as be
from pedidos.integracoes import oauth
from transferencias import regras

_OPERACAO = {"saida": "S", "entrada": "E"}
_DEPOSITO = {"saida": "origem_deposito_id", "entrada": "destino_deposito_id"}
SIMULTANEOS = 3          # SKUs ao mesmo tempo: 2,6 s por SKU em série dariam 7 min em 160 SKUs
_MAX_INCERTOS = 3        # seguidos: o Bling está fora, parar em vez de criar mais dúvidas


class LancamentoParado(Exception):
    """Não dá para seguir agora; o que já foi lançado está gravado."""


def conferir_saldo(repo, repo_int, t: dict, http=None, dormir=time.sleep) -> list:
    """Saldo AO VIVO da origem → SKUs que ficariam negativos (não bloqueia, pergunta)."""
    itens = repo.listar_itens([t["id"]])
    token = oauth.obter_access_token("bling", repo_int, http)
    ids = [i["id_produto_bling"] for i in regras.a_lancar(t, itens)]
    return regras.faltas_de_saldo(t, itens, be.consultar_saldos(token, ids, http, dormir))


class _Freio:
    """Espaça os envios de TODAS as threads: o limite do Bling é da conta."""

    def __init__(self, dormir, relogio):
        self._trava, self._proximo = threading.Lock(), None
        self._dormir, self._relogio = dormir, relogio

    def esperar(self):
        with self._trava:
            agora = self._relogio()
            vez = agora if self._proximo is None else max(agora, self._proximo)
            self._proximo = vez + be.INTERVALO_S
        if vez > agora:
            self._dormir(vez - agora)


def lancar(repo, repo_int, t: dict, usuario: str, http=None, progresso=None,
           dormir=time.sleep, relogio=time.monotonic, simultaneos: int = SIMULTANEOS, nome: str = "") -> dict:
    """
    Lança tudo o que falta e, se fechou, finaliza. → {"finalizada", "faltam"}.
    LancamentoParado se o Bling estiver indisponível.
    `nome` de quem finalizou: o primeiro nome vai na observação do Bling.
    """
    http = http or be._http_default()
    token = oauth.obter_access_token("bling", repo_int, http)      # falhou aqui: nada mudou
    if t["status"] == regras.SEPARADA:
        if not repo.transicionar(t["id"], regras.SEPARADA, regras.LANCANDO, usuario):
            raise LancamentoParado("Outra pessoa mudou esta transferência antes.")

    obs = regras.observacao(t, nome or usuario)
    fila = regras.a_lancar(t, regras.ordenar(repo.listar_itens([t["id"]])))
    freio, parar = _Freio(dormir, relogio), threading.Event()
    parado, incertos = [], [0]                   # incertos seguidos; o GIL basta para o contador

    def _um_sku(item: dict) -> None:
        """Saída e depois entrada de UM SKU (roda em thread: nada de Streamlit aqui)."""
        try:
            for perna in regras.pernas(t):
                estado = regras.perna_estado(item, perna)
                if estado == regras.FEITA:
                    continue
                # Montado ANTES de reclamar: se falhar aqui, nada fica em dúvida
                payload = be.montar_lancamento(
                    item["id_produto_bling"], t[_DEPOSITO[perna]], _OPERACAO[perna],
                    regras.quantidade_efetiva(item), obs)
                if (parar.is_set() or estado == regras.ENVIANDO
                        or not repo.reclamar_perna(item["id"], perna)):
                    return                                # parando, incerto, ou outra tela está nele
                freio.esperar()
                try:
                    lancamento_id = be.lancar(token, payload, http, dormir)
                except (be.LancamentoRecusado, be.BlingIndisponivel) as exc:
                    repo.liberar_perna(item["id"], perna, str(exc))
                    raise
                repo.concluir_perna(item["id"], perna, lancamento_id)
                incertos[0] = 0
        except be.LancamentoRecusado:
            pass                                          # só este SKU; o erro ficou gravado
        except be.LancamentoIncerto as exc:
            repo.anotar_erro(item["id"], str(exc))
            incertos[0] += 1
            if incertos[0] >= _MAX_INCERTOS:
                parado.append(str(exc))
                parar.set()
        except be.BlingIndisponivel as exc:
            parado.append(str(exc))
            parar.set()
        except Exception:
            parar.set()                                   # banco fora etc.: não começar outros
            raise

    with ThreadPoolExecutor(simultaneos) as pool:
        em_voo = set()
        try:
            for n, item in enumerate(fila):
                while len(em_voo) >= simultaneos:
                    prontos, em_voo = wait(em_voo, return_when=FIRST_COMPLETED)
                    for f in prontos:
                        f.result()
                if parar.is_set():
                    break
                if progresso:
                    progresso(n, len(fila), item)
                em_voo.add(pool.submit(_um_sku, item))
            for f in em_voo:
                f.result()
        except BaseException:                             # inclui a interrupção do Streamlit
            parar.set()                                   # o que está em voo termina e é gravado
            raise

    faltam = regras.a_lancar(t, repo.listar_itens([t["id"]]))
    finalizada = not faltam and repo.transicionar(
        t["id"], regras.LANCANDO, regras.FINALIZADA, usuario)
    try:
        repo_int.registrar_evento(
            "bling", "transferencia_estoque", not faltam,
            detalhe={"transferencia": regras.codigo(t["numero"]), "skus": len(fila),
                     "faltam": len(faltam), "parado": parado[0] if parado else None}, usuario=usuario)
    except Exception:
        pass                                              # auditoria não derruba o que já foi feito
    if parado:
        raise LancamentoParado(parado[0])
    return {"finalizada": bool(finalizada), "faltam": len(faltam)}
