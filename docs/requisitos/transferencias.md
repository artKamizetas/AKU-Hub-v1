# Transferências entre depósitos

**Status (22/12/2026):** entregas 1 (gerar, salvar, reservar, conferir) e 2 (lançar no Bling, com teste
real de 1 peça, ida e volta) em produção. Entrega 3 (recebimento, divergências, recolhimento e
transferência entre lojas) implementada; exige o DDL 012.

## Fluxo

```
Logística: fila Separar ──"Gerar transferência"──▶ RASCUNHO ──▶ EM SEPARAÇÃO ──▶ SEPARADA ──▶ FINALIZADA
                                                   ajusta qtd.   imprime e        confere      Bling movimenta
                                                                 corrige o que saiu
RASCUNHO, EM SEPARAÇÃO e SEPARADA podem ser canceladas; SEPARADA volta para EM SEPARAÇÃO.
```

- Uma transferência por loja, com o que está na tela da Logística (respeita os filtros).
- **Três quantidades por item:** sugerida (imutável), pedida (editável no rascunho) e separada
  (editável na separação; vazia = igual à pedida). O banco impõe isso por trigger (DDL 011).
- **Reserva:** a transferência aberta tira as peças do saldo do CD na fila e as soma ao estoque da loja
  ("A caminho"). Por isso pode haver mais de uma aberta por loja sem sugerir a mesma peça duas vezes.
- **Depois de finalizar**, a reserva continua até o espelho ser lido com 90 minutos de folga
  (`regras.ATRASO_ESPELHO`): a pipeline atualiza de hora em hora e, sem isso, a fila repetiria o
  que acabou de sair.
- Acesso: admin, supervisor e estoque.
- FINALIZADA significa sempre que o Hub lançou tudo no Bling (o banco impede o contrário).

## Processo (29/12/2026)
| Etapa | Status | Envio (CD → loja) | Recolhimento (loja → CD) |
|---|---|---|---|
| 1 | RASCUNHO | supervisor ou admin: "Aprovar e separar" | a loja: "Começar a contar" |
| 2 | EM_SEPARACAO | CD separa e confere no papel | a loja conta |
| 3 | SEPARADA → LANCANDO | "Carro saiu": lança no Bling | idem, pela loja |
| 4 | FINALIZADA | a loja: "Recebi tudo" ou "Tem diferença" | o CD |

- "Mudar a lista" volta de EM_SEPARACAO para RASCUNHO e apaga o que foi contado.
- `app.usuario.local` (DDL 014) limita o que a pessoa vê e recebe (`regras.visivel`, `pode_receber`,
  `pode_despachar`). Vazio = todos os locais, como antes do DDL.
- Parada há mais de um dia (domingo não conta) aparece com 🟠 na lista.

## Decisões do Diogo (22/12/2026)
1. O Bling é movimentado quando o **CD finaliza**. O ok da loja é só gestão interna.
2. Finalizam admin, supervisor e estoque.
3. A loja confere o recebimento e sinaliza divergência; o Hub trata (tabela da entrega 3, aprovada).
4. Pode haver mais de uma transferência aberta por loja.

## Entrega 2: finalizar no Bling
Fatos da API v3 (openapi oficial lida em 22/12/2026):
- **Não existe endpoint de transferência.** Só `POST /estoques`, um produto e um depósito por chamada
  (`operacao` E = entrada, S = saída, B = balanço). Uma transferência = 2 lançamentos por SKU.
- Não dá para listar nem apagar lançamentos; `PUT /estoques/{id}` só muda preço, custo e observação.
- Limite de 3 requisições/s na conta: 133 SKUs = 266 chamadas, no mínimo 1min30.
- O app precisa do escopo **Estoques**.

- `GET /estoques/saldos` sem `filtroSaldoEstoque` traz todos os depósitos, inclusive zero e negativo (100
  produtos em ~0,5 s). A variante por depósito voltou vazia no teste com o filtro 0: não usar.

**Quem chama é o Streamlit** (decisão do Diogo, 22/12/2026), não uma função no Supabase: a conexão OAuth já
vive ali e dois sistemas disputariam a renovação do token. Preço: a tela precisa ficar aberta.

Como funciona (`transferencias/lancador.py`):
1. Confere o saldo ao vivo da origem. Se faltar, pergunta ("Lançar mesmo assim") em vez de lançar.
2. SEPARADA → LANCANDO. Por SKU, saída e depois entrada. Cada lançamento é marcado ENVIANDO no banco
   **antes** do envio (compare-and-swap: duas telas nunca enviam o mesmo) e FEITA com o id do Bling depois.
3. Tudo feito → FINALIZADA. Parou no meio → "Concluir lançamento" continua de onde parou.

| Resposta do Bling | O que se sabe | O que o Hub faz |
|---|---|---|
| 4xx | não lançou | mostra o motivo, segue com os outros SKUs |
| sem conexão, 401, 403, limite | não lançou | para; nada fica em dúvida |
| tempo esgotado, 5xx | **pode** ter lançado | não reenvia; a pessoa confere no Bling e responde "Está" ou "Não está" |

Observação de cada lançamento: `Transferência T-0012: CD → Natal (Diogo)`, com o primeiro
nome de quem finalizou. Vai sem preço nem custo.
**Teste real (22/12/2026, SES015CAMDIA-P, T-0001 e T-0002):** CD 183 → 182 → 183, Mossoró 0 → 1 → 0, custo
do produto inalterado (33,20). Medido em série: 2,6 s por SKU (envio 0,75 s, cada gravação 0,28 s). Por isso
vão 3 SKUs ao mesmo tempo, com freio de 3 envios/s: estimativa de ~2min40 para 160 SKUs (simulada; o envio
simultâneo ainda não rodou contra o Bling real).

## Entrega 3: recebimento e divergências
A loja confere na **folha impressa** (Imprimir folha de conferência: enviado + espaço para anotar) e dá baixa
no computador, em **A receber**: já vem tudo igual ao enviado e ela digita só o que
chegou diferente (Chegou, Defeito, produto fora da lista). É gestão interna, o Bling não muda. Cada
diferença vira uma pendência na aba **Divergências** (com aviso na Logística), que outra pessoa decide:

| Motivo | Decisão | Ajuste no Bling |
|---|---|---|
| Faltou | Não saiu da origem | devolve destino → origem |
| Faltou | Perda (só admin/supervisor) | só a saída do destino |
| Veio a mais | Veio mesmo a mais | origem → destino da sobra |
| Com defeito | Mover | destino → depósito Peças com defeito |
| qualquer | Contagem errada | nada |

- **Trocada** não é um motivo: é um Faltou (o esperado) mais um Veio a mais (o que veio), cada um com a sua
  decisão. O efeito no Bling é o mesmo.
- O ajuste é uma transferência comum (`tipo` AJUSTE ou PERDA, ligada por `vinculo_id`) que nasce SEPARADA:
  usa o mesmo "Finalizar no Bling", com a mesma conferência de saldo. A mesma decisão em vários SKUs vira um
  ajuste só. Ajuste não volta para a loja receber.
- Ajuste cancelado reabre a divergência (trigger do DDL 012). Cada pendência é reclamada por
  compare-and-swap: duas pessoas não geram dois ajustes.
- Perfil **loja**: vê o que está a caminho dela e os recolhimentos dela.

## Entrega 4: Revisão de estoque (DDL 016)
Aba da página Transferências: imprimir a folha → contar → digitar → o supervisor corrige no Bling.

**O que entra na lista é calculado, não gravado** (`revisao.a_contar`), então vale também para as
transferências antigas e ninguém precisa lembrar de lançar:
- a origem separou **menos que o pedido**;
- houve divergência no recebimento, já decidida e com o ajuste já lançado no Bling;
- saldo negativo (atrás de um interruptor: são centenas nas lojas).

O produto sai da lista com uma contagem feita **depois** do fato. Só a contagem é gravada
(`app.contagem_estoque`: CONTADA → ENVIANDO → FEITA, ou DESCARTADA = contar de novo).

- **Vai ao Bling só a diferença**: `contado + já separadas − saldo do Bling lido ao registrar`. Balanço
  (operação B) apagaria a venda feita entre contar e lançar. Bateu = encerra sem lançar nada.
- **Já separadas**: peças fora do nicho com o carro ainda no CD; estão no saldo do Bling, então somam.
- **Não registra** o produto que está em separação, sendo lançado, chegando sem recebimento, com ajuste por
  lançar ou com divergência sem decisão: não dá para saber de que lado a peça está.
- **Uma diferença, uma correção**: índice único garante uma contagem viva por local × produto.
- Quem conta: qualquer perfil do local. Quem corrige: supervisor ou admin, inclusive a contagem da loja.
- O que não dá para contar agora fica **fora da folha**, num aviso com o motivo; entra sozinho depois.
- **Venda na loja errada** (Daily): produto contado depois da venda vem desmarcado na correção
  (`revisao.contados_desde`), senão o mesmo erro seria acertado duas vezes.
- A folha traz **só o tamanho que falhou**, não o modelo inteiro (decisão do Diogo, 30/12/2026).
- Folha **cega**: não mostra o saldo do Bling, para ninguém "achar" o número esperado.
- **Por que não a aba Divergências:** as decisões dela desfazem lançamento que já foi para o destino. A peça não
  achada na separação nunca foi lançada; "devolver" criaria estoque que não existe.

## Tela

Lista no topo (número, trajeto, próximo passo e de quem, peças, parada há quanto tempo) → a escolhida abre
embaixo: trilha das etapas, botões, tabela. Finalizada continua em *Em andamento* até a loja confirmar.
Quantidade digitada é gravada na hora, célula a célula (`ui_editor.py`; a do recebimento em
`recebimento_rascunho`): dá para sair e voltar. O lançamento roda numa janela por cima da tela, para a barra
ficar sempre à vista.

**Recolhimento** (loja → CD): botão na fila Recolher da Logística, com os filtros da tela. **Nova
transferência**: de qualquer depósito para qualquer outro; nasce vazia e os produtos são incluídos na tela.
As duas seguem o mesmo fluxo, e quem recebe confirma.

## Código
`transferencias/regras.py` (puro), `transferencias/repositorio.py` (única porta de escrita),
`transferencias/lancador.py`, `pedidos/integracoes/bling_estoque.py` (cliente),
`pages/6_Transferencias.py`, `processar_logistica(movimentos=...)`, `ui_recebimento.py`, `ui_editor.py`,
`transferencias/revisao.py`, `ui_revisao.py`, `docs/sql/016_app_contagem_estoque.sql`,
`docs/sql/011_app_transferencia.sql`, `docs/sql/012_app_transferencia_recebimento.sql`,
`tests/test_transferencias.py`, `tests/test_revisao_estoque.py`.
