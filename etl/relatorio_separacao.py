"""
relatorio_separacao.py — Lista de separação impressa (Reposição de Loja)

Transforma a fila da Logística (`processar_logistica`) no documento que o
operador do CD imprime para separar: uma seção por loja, agrupada por Colégio →
Modelo, com os tamanhos lado a lado (a grade), total por modelo e caixa de
conferência. Só entra o que tem `Separar > 0`.

Também monta o mapa de gavetas da loja (`montar_mapa_html`), para etiquetar.

Puro: recebe o DataFrame e devolve estruturas/HTML. A página só entrega o
resultado ao navegador (imprimir ou baixar).
"""

import html

import pandas as pd

from pedidos import grade


def montar_linhas(df: pd.DataFrame) -> list:
    """
    Linhas do relatório, uma por loja × modelo:
        {loja, colegio, modelo, produto, tamanhos: [(tamanho, qtd)], total,
         no_cd: {tamanho: saldo no CD}}
    Ordenadas por loja → colégio → modelo; tamanhos na ordem da grade.
    """
    if df is None or len(df) == 0:
        return []
    separar = df[df["Separar"] > 0]
    linhas = []
    for (loja, colegio, modelo), grupo in separar.groupby(["Loja", "Colegio", "Modelo"], sort=True):
        por_tamanho = grupo.groupby("Tamanho")["Separar"].sum()
        tamanhos = [(t, int(por_tamanho[t])) for t in grade.ordenar_tamanhos(por_tamanho.index)]
        linhas.append({
            "loja": loja, "colegio": colegio, "modelo": modelo,
            "produto": grade.produto_sem_variacao(grupo["Produto"].iloc[0]),
            "tamanhos": tamanhos,
            "no_cd": ({t: int(q) for t, q in grupo.groupby("Tamanho")["EstoqueCentral"].sum().items()}
                      if "EstoqueCentral" in grupo else {}),
            "total": int(grupo["Separar"].sum()),
        })
    return linhas


_ESTILO = """
  @page { size: A4; margin: 12mm; }
  * { box-sizing: border-box; }
  body { font-family: Arial, Helvetica, sans-serif; font-size: 11px; color: #000; margin: 0; }
  section { page-break-after: always; }
  section:last-of-type { page-break-after: auto; }
  header { display: flex; justify-content: space-between; align-items: flex-end;
           border-bottom: 2px solid #000; padding-bottom: 4px; margin-bottom: 8px; }
  h1 { font-size: 18px; margin: 0; }
  h2 { font-size: 13px; margin: 12px 0 4px; }
  .resumo { text-align: right; font-size: 11px; }
  table { width: 100%; border-collapse: collapse; page-break-inside: auto; }
  tr { page-break-inside: avoid; }
  th, td { border: 1px solid #777; padding: 3px 5px; vertical-align: middle; text-align: left; }
  th { background: #eee; font-size: 10px; }
  td.modelo { font-family: "Courier New", monospace; white-space: nowrap; }
  td.total, th.total { text-align: right; width: 44px; font-weight: bold; }
  td.ok, th.ok { width: 26px; }
  /* Larguras fixas: as colunas alinham entre os colégios e a linha só cresce para baixo */
  table.sep { table-layout: fixed; }
  table.sep td { padding: 1px 4px; overflow-wrap: break-word; }
  .sep .c-modelo { width: 104px; }
  .sep .c-produto { width: 225px; }
  .sep td.c-produto { font-size: 10px; }
  .sep .c-total { width: 38px; }
  .sep td.modelo { font-size: 10.5px; white-space: normal; }
  /* Caixinha: tamanho + quantidade em destaque | estoque do CD em letra fina | espaço para anotar à mão */
  .t { display: inline-flex; border: 1px solid #888; border-radius: 3px; margin: 1px 3px 1px 0;
       vertical-align: middle; white-space: nowrap; }
  .t .tirar { display: flex; align-items: center; gap: 4px; padding: 0 4px; font-size: 13px;
              font-weight: bold; }
  .t .qtd { font-size: 18px; line-height: 20px; }
  .t .est { border-left: 1px solid #888; padding: 1px 4px 0; font-size: 9.5px; line-height: 10px;
            color: #333; text-align: center; }
  .t .est small { display: block; font-size: 7px; line-height: 8px; }
  .t .anotar { width: 34px; }
  .t.pouco { border-color: #000; outline: 1px solid #000; }
  .t.pouco .est { border-left-color: #000; }
  .legenda { margin: 0 0 6px; }
  .rodape { margin-top: 18px; display: flex; gap: 24px; }
  .rodape div { flex: 1; border-top: 1px solid #000; padding-top: 3px; font-size: 10px; }
  .vazio { font-size: 13px; margin-top: 24px; }
"""


def _tamanho_html(tamanho, qtd: int, no_cd, pouco: int) -> str:
    """Caixinha de um tamanho: quanto separar em destaque | estoque do CD | espaço para anotar o separado."""
    tem_pouco = no_cd is not None and no_cd <= pouco
    estoque = f'<span class="est"><small>est:</small>{no_cd}</span>' if no_cd is not None else ""
    return (f'<span class="t{" pouco" if tem_pouco else ""}"><span class="tirar">'
            f'{html.escape(str(tamanho))}<span class="qtd">{qtd}</span></span>{estoque}'
            '<span class="est anotar"></span></span>')


def _secao_loja(loja: str, linhas: list, data_texto: str, pouco: int, codigo: str = "",
                origem: str = "CD") -> str:
    total = sum(l["total"] for l in linhas)
    do_cd = origem == "CD"
    onde = "no CD" if do_cd else f"em {html.escape(origem)}"
    codigo = " " + html.escape(codigo) if codigo else ""
    titulo = (f"Separação{codigo} — {html.escape(str(loja))}" if do_cd
              else f"Recolhimento{codigo} — {html.escape(origem)} → {html.escape(str(loja))}")
    partes = [
        "<section>",
        "<header>",
        f"<h1>{titulo}</h1>",
        f'<div class="resumo">{html.escape(data_texto)}<br>'
        f"<b>{total}</b> peças · {len(linhas)} modelos</div>",
        "</header>",
    ]
    legenda = ("Número grande = quantas separar. <b>Espaço em branco</b> = escreva quantas você separou de fato "
               "(0 se não encontrou).")
    if any(l["no_cd"] for l in linhas):
        legenda += (f" <b>est:</b> = estoque do tamanho {onde} antes de separar. "
                    + (f"Borda grossa = tem pouco (até {pouco}): procure também entre os outros "
                       "tamanhos do modelo no nicho antes de marcar como não encontrado." if do_cd else ""))
    partes.append(f'<p class="legenda">{legenda}</p>')
    colegio_atual = None
    for linha in linhas:
        if linha["colegio"] != colegio_atual:
            if colegio_atual is not None:
                partes.append("</tbody></table>")
            colegio_atual = linha["colegio"]
            pecas = sum(l["total"] for l in linhas if l["colegio"] == colegio_atual)
            partes.append(f"<h2>{html.escape(str(colegio_atual) or 'Sem colégio')} — {pecas} peças</h2>")
            partes.append(
                '<table class="sep"><thead><tr><th class="c-modelo">Modelo</th>'
                '<th class="c-produto">Produto</th><th>Tamanho · separar · estoque · separado</th>'
                '<th class="total c-total">Total</th><th class="ok">OK</th></tr></thead><tbody>')
        tamanhos = "".join(_tamanho_html(t, q, linha["no_cd"].get(t), pouco) for t, q in linha["tamanhos"])
        partes.append(
            f'<tr><td class="modelo">{html.escape(str(linha["modelo"]))}</td>'
            f'<td class="c-produto">{html.escape(str(linha["produto"]))}</td><td>{tamanhos}</td>'
            f'<td class="total">{linha["total"]}</td><td class="ok"></td></tr>')
    if colegio_atual is not None:
        partes.append("</tbody></table>")
    partes.append('<div class="rodape"><div>Separado por</div><div>Conferido por</div>'
                  f"<div>Recebido {'na loja' if do_cd else 'no ' + html.escape(str(loja))} por</div></div>")
    partes.append("</section>")
    return "\n".join(partes)


def montar_conferencia_html(df: pd.DataFrame, codigo: str, origem: str, destino: str, data=None,
                            imprimir_ao_abrir: bool = False) -> str:
    """
    Folha de conferência do recebimento (A4): o que foi enviado, com espaço para
    anotar à mão o que chegou. Mesma ordem da tela onde se dá baixa.
    `df` no formato de `montar_linhas` (Separar = enviado).
    """
    data_texto = (pd.Timestamp.now() if data is None else pd.Timestamp(data)).strftime("%d/%m/%Y %H:%M")
    linhas = montar_linhas(df)
    partes = [
        "<section><header>",
        f"<h1>Conferência {html.escape(codigo)} — {html.escape(origem)} → {html.escape(destino)}</h1>",
        f'<div class="resumo">{html.escape(data_texto)}<br><b>{sum(l["total"] for l in linhas)}</b> peças · '
        f"{len(linhas)} modelos</div></header>",
        '<p class="legenda">Número grande = quantas foram enviadas. <b>Bateu tudo no modelo:</b> marque OK. '
        "<b>Não bateu:</b> escreva quantas chegaram no espaço ao lado do tamanho. Peça com defeito: anote o "
        "tamanho e a quantidade na coluna Defeito.</p>",
    ]
    for colegio in dict.fromkeys(l["colegio"] for l in linhas):
        grupo = [l for l in linhas if l["colegio"] == colegio]
        partes.append(f"<h2>{html.escape(str(colegio) or 'Sem colégio')} — {sum(l['total'] for l in grupo)} peças</h2>"
                      '<table class="sep"><thead><tr><th class="c-modelo">Modelo</th><th class="c-produto">Produto</th>'
                      '<th>Tamanho · enviada · chegou</th><th class="total c-total">Total</th>'
                      '<th class="ok">OK</th><th style="width:74px">Defeito</th></tr></thead><tbody>')
        for l in grupo:
            tamanhos = "".join(
                f'<span class="t"><span class="tirar">{html.escape(str(t))}<span class="qtd">{q}</span></span>'
                '<span class="est anotar"></span></span>' for t, q in l["tamanhos"])
            partes.append(f'<tr><td class="modelo">{html.escape(str(l["modelo"]))}</td>'
                          f'<td class="c-produto">{html.escape(str(l["produto"]))}</td><td>{tamanhos}</td>'
                          f'<td class="total">{l["total"]}</td><td class="ok"></td><td></td></tr>')
        partes.append("</tbody></table>")
    partes.append("<h2>Chegou e não está na lista</h2><table><thead><tr><th>SKU da etiqueta</th><th>Produto</th>"
                  '<th style="width:70px">Peças</th></tr></thead><tbody>'
                  + '<tr><td style="height:22px"></td><td></td><td></td></tr>' * 3 + "</tbody></table>"
                  '<div class="rodape"><div>Conferido por</div><div>Data</div></div></section>')
    script = "<script>window.onload = function () { window.print(); };</script>" if imprimir_ao_abrir else ""
    return ('<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">'
            f"<title>Conferência {html.escape(codigo)}</title><style>{_ESTILO}</style></head>"
            f"<body>{''.join(partes)}{script}</body></html>")


def montar_html(df: pd.DataFrame, data=None, imprimir_ao_abrir: bool = False,
                pouco: int = 5, codigo: str = "", origem: str = "CD") -> str:
    """
    Documento HTML (A4, CSS de impressão) da separação. Uma página por loja.
    `imprimir_ao_abrir=True` chama o diálogo de impressão do navegador ao carregar.
    `pouco`: saldo do CD até o qual o tamanho sai destacado (a página passa um atado).
    `codigo`: número da transferência no título (ex.: "T-0012").
    `origem`: de onde as peças saem. Fora do CD, o documento é um Recolhimento, sem
    a borda de "tem pouco" (é aviso sobre os nichos do CD).
    """
    data_texto = pd.Timestamp.now() if data is None else pd.Timestamp(data)
    data_texto = data_texto.strftime("%d/%m/%Y %H:%M")
    linhas = montar_linhas(df)

    corpo = []
    for loja in dict.fromkeys(l["loja"] for l in linhas):
        corpo.append(_secao_loja(loja, [l for l in linhas if l["loja"] == loja], data_texto,
                                  pouco if origem == "CD" else -1, codigo, origem))
    if not corpo:
        corpo.append(f'<p class="vazio">Nada a separar em {html.escape(data_texto)}.</p>')

    script = "<script>window.onload = function () { window.print(); };</script>" if imprimir_ao_abrir else ""
    return (
        '<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">'
        f"<title>Separação {html.escape(data_texto)}</title><style>{_ESTILO}</style></head>"
        f"<body>{''.join(corpo)}{script}</body></html>"
    )


def montar_mapa_html(mapa: pd.DataFrame, loja: str, data=None, imprimir_ao_abrir: bool = False) -> str:
    """
    Mapa de gavetas da loja (A4) para arrumar e etiquetar: um modelo por linha,
    agrupado por colégio, com o nº da gaveta em branco para a loja anotar.
    `mapa` = `logistica.mapa_de_gavetas`; só entram os modelos com gaveta.
    """
    data_texto = (pd.Timestamp.now() if data is None else pd.Timestamp(data)).strftime("%d/%m/%Y")
    com = mapa[mapa["TemGaveta"].astype(bool)].sort_values(["Colegio", "SuperCategoria", "Modelo"])
    gavetas = f"{float(com['Vagas'].sum()):g}".replace(".", ",")
    partes = [
        "<section><header>",
        f"<h1>Mapa de gavetas — {html.escape(str(loja))}</h1>",
        f'<div class="resumo">{html.escape(data_texto)}<br><b>{gavetas}</b> gavetas · '
        f"{len(com)} modelos</div></header>",
        "<p>A gaveta é do modelo o ano todo, mesmo vazia. <b>Meia</b> = divide a gaveta com outro "
        "modelo de meia gaveta. Anote o número da gaveta e etiquete.</p>",
    ]
    for colegio, grupo in com.groupby("Colegio", sort=True):
        partes.append(f"<h2>{html.escape(str(colegio) or 'Sem colégio')}</h2>")
        partes.append("<table><thead><tr><th>Modelo</th><th>Produto</th><th>Vaga</th>"
                      '<th class="total">Cabem</th><th style="width:70px">Gaveta nº</th>'
                      "</tr></thead><tbody>")
        for l in grupo.to_dict("records"):
            partes.append(
                f'<tr><td class="modelo">{html.escape(str(l["Modelo"]))}</td>'
                f'<td>{html.escape(str(l["Produto"]))}</td><td>{html.escape(str(l["Vaga"]))}</td>'
                f'<td class="total">{int(l["Capacidade"])}</td><td></td></tr>')
        partes.append("</tbody></table>")
    partes.append("</section>")
    script = "<script>window.onload = function () { window.print(); };</script>" if imprimir_ao_abrir else ""
    return (
        '<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">'
        f"<title>Mapa de gavetas {html.escape(str(loja))}</title><style>{_ESTILO}</style></head>"
        f"<body>{''.join(partes)}{script}</body></html>"
    )


def montar_contagem_html(linhas: list, local: str, data=None, imprimir_ao_abrir: bool = False) -> str:
    """
    Folha de contagem (A4) da Revisão de estoque. Contagem CEGA: não mostra o saldo do
    Bling, para ninguém "achar" o número que já espera. `linhas` = `revisao.a_contar`.
    """
    data_texto = (pd.Timestamp.now() if data is None else pd.Timestamp(data)).strftime("%d/%m/%Y %H:%M")
    e = lambda v: html.escape(str(v))
    partes = [f'<section><header><h1>Contagem de estoque — {e(local)}</h1><div class="resumo">{data_texto}<br>'
              f"<b>{len(linhas)}</b> produtos</div></header>"
              '<p class="legenda">Conte <b>todas as peças boas do tamanho</b> no estoque, e escreva o total. Não achou '
              "nenhuma: escreva 0. Peças já separadas, esperando o carro, ficam <b>fora</b> da conta.</p>"]
    for colegio in dict.fromkeys(l["colegio"] for l in linhas):
        partes.append(f"<h2>{e(colegio or 'Sem colégio')}</h2><table><thead><tr><th style=\"width:150px\">SKU</th>"
                      '<th>Produto</th><th style="width:44px">Tam.</th><th style="width:170px">Por que contar</th>'
                      '<th style="width:70px">Contado</th></tr></thead><tbody>')
        for l in (x for x in linhas if x["colegio"] == colegio):
            partes.append(f'<tr><td class="modelo">{e(l["sku"])}</td><td>{e(l["produto"])}</td>'
                          f'<td><b>{e(l["tamanho"])}</b></td><td>{e(l["motivo"])}</td><td style="height:24px"></td></tr>')
        partes.append("</tbody></table>")
    partes.append('<div class="rodape"><div>Contado por</div><div>Data e hora</div></div></section>')
    script = "<script>window.onload = function () { window.print(); };</script>" if imprimir_ao_abrir else ""
    return ('<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">'
            f"<title>Contagem {e(local)}</title><style>{_ESTILO}</style></head>"
            f"<body>{''.join(partes)}{script}</body></html>")
