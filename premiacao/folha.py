"""
folha.py — A folha de premiação impressa: o resumo do mês e um recibo por pessoa.

Puro: recebe as linhas (do motor ou do fechamento gravado) e devolve HTML A4.
"""

import html

import pandas as pd

from premiacao import planos
from premiacao.fechamento import nome_mes
from premiacao.motor import _br, total

_ESTILO = """
  @page { size: A4; margin: 14mm; }
  * { box-sizing: border-box; }
  body { font-family: Arial, Helvetica, sans-serif; font-size: 12px; color: #000; margin: 0; }
  h1 { font-size: 18px; margin: 0 0 2px; }
  .sub { color: #333; margin-bottom: 10px; }
  table { width: 100%; border-collapse: collapse; }
  th, td { border: 1px solid #777; padding: 5px 6px; text-align: left; }
  .n { text-align: right; white-space: nowrap; }
  .t td { font-weight: 700; border-top: 2px solid #000; }
  .ass { margin-top: 34px; display: flex; gap: 40px; }
  .ass div { flex: 1; border-top: 1px solid #000; padding-top: 4px; }
  .recibos { page-break-before: always; }
  .recibo { border: 1px solid #000; padding: 12px; margin-bottom: 14px; page-break-inside: avoid; }
  .recibo h2 { font-size: 15px; margin: 0 0 2px; }
"""


def _r(v) -> str:
    return f"R$ {_br(v)}"


def _funcao(l: dict) -> str:
    nome = planos.FUNCOES[l["funcao"]]
    return f"{nome} {l['cargo']}" if l["cargo"] else nome


def montar_html(linhas: list, competencia: str, situacao: str, imprimir_ao_abrir: bool = False) -> str:
    """`situacao`: a frase que diz se vale como pagamento ("Fechado em … por …" ou "PRÉVIA")."""
    e = html.escape
    corpo = "".join(
        f"<tr><td>{e(l['nome'])}</td><td>{e(l['unidade'])}</td><td>{e(_funcao(l))}</td>"
        f"<td class=n>{_br(l['venda'])}</td><td>{planos.NOMES_NIVEL.get(l['nivel'], '')}</td>"
        f"<td class=n>{_br(l['comissao'])}</td><td class=n>{_br(l['bonus'])}</td>"
        f"<td class=n>{_br(l['ajuste'])}</td><td class=n>{_br(l['total'])}</td></tr>" for l in linhas)
    recibos = "".join(
        f"<div class=recibo><h2>{e(l['nome'])}</h2><div class=sub>{e(_funcao(l))} · {e(l['unidade'] or '—')} · "
        f"{nome_mes(competencia)} · {e(situacao)}</div><table>"
        + "".join(f"<tr><td>{e(m['rotulo'])}</td><td>{e(m['conta'])}</td><td class=n>{_r(m['valor'])}</td></tr>"
                  for m in l["memoria"])
        + f"<tr class=t><td colspan=2>Total</td><td class=n>{_r(l['total'])}</td></tr></table>"
          "<div class=ass><div>Assinatura</div><div>Data</div></div></div>" for l in linhas)
    script = "<script>window.onload = () => window.print()</script>" if imprimir_ao_abrir else ""
    return (f"<!DOCTYPE html><html lang=pt-BR><head><meta charset=utf-8><title>Premiação {nome_mes(competencia)}"
            f"</title><style>{_ESTILO}</style></head><body><h1>Premiação de {nome_mes(competencia)}</h1>"
            f"<div class=sub>{e(situacao)}</div><table><tr><th>Pessoa</th><th>Loja</th><th>Função</th>"
            "<th class=n>Venda (R$)</th><th>Meta</th><th class=n>Comissão</th><th class=n>Bônus</th>"
            f"<th class=n>Ajuste</th><th class=n>Total (R$)</th></tr>{corpo}"
            f"<tr class=t><td colspan=8>Total</td><td class=n>{_br(total(linhas))}</td></tr></table>"
            "<div class=ass><div>Diretoria</div><div>Data</div></div>"
            f"<div class=recibos>{recibos}</div>{script}</body></html>")


def montar_csv(linhas: list) -> bytes:
    """Abre direto no Excel em português (ponto e vírgula, decimal com vírgula)."""
    df = pd.DataFrame([{
        "Pessoa": l["nome"], "Loja": l["unidade"], "Função": _funcao(l), "Venda": l["venda"],
        "Meta atingida": planos.NOMES_NIVEL.get(l["nivel"], ""), "Comissão": l["comissao"], "Bônus": l["bonus"],
        "Ajuste": l["ajuste"], "Total": l["total"],
        "Como foi calculado": " | ".join(f"{m['rotulo']}: {m['conta']}" for m in l["memoria"])} for l in linhas])
    return df.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")
