# Cotas de vendedor — níveis, definição do mês e entrada/saída no meio do mês

Dez/2026. Complementa `metas-escalonadas.md` §2.4 (que descrevia o rateio ao vivo
por peso, agora a fase "antes de definir"). Decisão em `docs/decisoes.md` (2026-12).

## 1. Problema

- A meta do vendedor era `meta da loja × peso ÷ Σ pesos`, **recalculada a cada
  leitura**: qualquer mudança na equipe mexia na meta de todos, inclusive nos dias
  passados. Não havia como "fechar" o mês.
- O peso era digitado vendedor a vendedor; não havia o conceito de nível.
- A tela mostrava sugestões do Bling como se fossem atribuições salvas.

## 2. Modelo

Peso efetivo de um vendedor no mês:

```
peso efetivo = peso do nível × fator individual (jornada) × fração de dias trabalhados
```

- `daily.niveis_vendedor` = `{nome: peso}`. Sugestão inicial: Nível 1 = 1,0;
  Nível 2 = 1,25; Nível 3 = 1,5. Sem nível = 1,0 (dados antigos dão o mesmo
  resultado de antes).
- Fator individual = o antigo `peso` (1,0 cheia; 0,5 meio período).
- Fração de dias = `(fim − inicio + 1) ÷ dias do mês`.

**Dois momentos por loja × mês:**

| Momento | Cota | Quem entra | Quem sai |
|---|---|---|---|
| Antes de definir | rateio ao vivo: peso efetivo ÷ Σ (fecha 100%) | redistribui | redistribui |
| Depois de "Definir cotas" | congelada (`cota`) | ganha cota de entrada, por cima | mantém a cota; equipe não absorve |

Cota de entrada = `peso efetivo do novo × (Σ cotas ÷ Σ pesos efetivos da equipe
definida)`. Exemplo: Natal, meta Ouro R$ 60.000, 2 × Nível 1 + 2 × Nível 2 (Σ = 4,6);
um Nível 1 entra no dia 16 de 30 → 1,0 × 15/30 ÷ 4,6 = 10,9% = R$ 6.522. A equipe
soma 110,9%.

## 3. Dados (`daily.vendedores_loja[AAAA-MM][vendedor_id]`)

| Campo | Herda? | Papel |
|---|---|---|
| `loja`, `ativo`, `nivel`, `peso` | sim | equipe |
| `inicio`, `fim` | não | janela de dias no mês; quem tem `fim` não é herdado |
| `cota` | não | fração da meta da loja — **governa** |
| `meta_definida`, `meta_loja_definida`, `definida_em`, `origem_cota` | não | auditoria (R$ no momento da definição; `definicao`/`entrada`/`manual`) |

A cota governa pelo percentual: se a meta da loja for corrigida depois, o R$ do
vendedor acompanha, e `auditoria_cotas` avisa na tela a diferença entre a meta da
loja na definição e a atual.

## 4. Tela (Configurações → Comercial)

- **Vendedores por loja**: a tabela mostra só o que vale no mês (coluna *Origem*:
  salva / herdada de AAAA-MM / não atribuído / inativo no Bling). Loja do Bling em
  coluna à parte + botão "Preencher com a loja do Bling". Colunas Nível, Jornada,
  Entrada (dia), Saída (dia), Cota (%) (editável só com a loja definida → vira cota
  manual). **Prévia em R$** (Prata/Ouro/Diamante por vendedor e soma × meta da loja)
  calculada por `metas_do_vendedor` sobre a edição, ao vivo. Ações: Salvar atribuição,
  Definir cotas — {loja}, Redefinir cotas — {loja} (popover de confirmação).
- **Níveis de vendedor**: cadastro nível → peso, com quanto cada nível vale em R$ de
  Ouro na equipe do mês corrente.

## 5. Daily

Meta do vendedor = cota × meta da loja. Run rate e ritmo necessário usam a janela de
dias do vendedor (quem entrou no dia 16 não aparece sempre atrasado).
