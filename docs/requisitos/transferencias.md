# Transferências entre depósitos

**Status (22/12/2026):** entregas 1 (gerar, salvar, reservar, conferir) e 2 (lançar no Bling)
implementadas; teste real de 1 peça, ida e volta, feito no mesmo dia. A conferência na loja (entrega 3)
ainda não existe.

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

## Decisões do Diogo (22/12/2026)
1. O Bling é movimentado quando o **CD finaliza**. O ok da loja é só gestão interna.
2. Finalizam admin, supervisor e estoque.
3. A loja confere o recebimento e sinaliza divergência; o Hub trata (proposta abaixo).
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

Observação de cada lançamento: `Transferência T-0012: CD → Natal`. Vai sem preço nem custo.
**Teste real (22/12/2026, SES015CAMDIA-P, T-0001 e T-0002):** CD 183 → 182 → 183, Mossoró 0 → 1 → 0, custo
do produto inalterado (33,20). Medido em série: 2,6 s por SKU (envio 0,75 s, cada gravação 0,28 s). Por isso
vão 3 SKUs ao mesmo tempo, com freio de 3 envios/s: estimativa de ~2min40 para 160 SKUs (simulada; o envio
simultâneo ainda não rodou contra o Bling real).

## Entrega 3: recebimento na loja (PROPOSTA, a validar)
A loja abre a transferência finalizada e confirma. Já vem tudo igual ao enviado; digita-se só o que
chegou diferente, com o motivo. Sem diferença = **Recebida**. Com diferença, cada SKU vira uma
**pendência**, que o CD ou o gestor encerra com uma destas saídas:

| O que houve | Saída | Efeito no Bling |
|---|---|---|
| Faltou e a peça está no CD | "Ficou no CD" | devolve loja → CD |
| Faltou e ninguém achou | "Perda" (só admin/supervisor) | baixa na loja |
| Veio a mais | "Enviada a mais" | CD → loja da sobra |
| Tamanho ou modelo trocado | "Trocada" | devolve o que não veio + envia o que veio |
| Chegou com defeito | "Defeito" | loja → depósito Peças com defeito |

Regras: nada se ajusta sozinho (a loja sinaliza, outra pessoa decide); todo ajuste nasce ligado à
transferência original; pendência aberta aparece na Logística até ser encerrada. Também entram aqui o
recolhimento loja → CD e a transferência entre lojas.

## Código
`transferencias/regras.py` (puro), `transferencias/repositorio.py` (única porta de escrita),
`transferencias/lancador.py`, `pedidos/integracoes/bling_estoque.py` (cliente),
`pages/6_Transferencias.py`, `processar_logistica(movimentos=...)`, `docs/sql/011_app_transferencia.sql`,
`tests/test_transferencias.py`.
