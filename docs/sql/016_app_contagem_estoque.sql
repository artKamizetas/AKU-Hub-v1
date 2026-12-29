-- =====================================================================
-- 016_app_contagem_estoque.sql — Revisão de estoque (contagem → correção no Bling)
--
-- A lista do que contar NÃO mora aqui: é calculada das transferências (separou menos
-- que o pedido, divergência no recebimento) e dos saldos negativos. Aqui só entra o
-- que alguém contou, com o saldo do Bling lido no mesmo momento.
--   CONTADA   espera o supervisor        ENVIANDO  o Hub está lançando a diferença
--   FEITA     lançada (ou bateu)         DESCARTADA  contar de novo
-- `separadas`: peças já fora do nicho e ainda no saldo do Bling (carro não saiu).
-- COMO APLICAR: python scripts/migrar.py aplicar
-- =====================================================================
create table app.contagem_estoque (
  id                uuid primary key default gen_random_uuid(),
  deposito_id       text not null,
  local             text not null,
  id_produto_bling  text not null,
  sku               text not null,
  produto           text not null default '',
  modelo            text not null default '',
  tamanho           text not null default '',
  colegio           text not null default '',
  motivo            text not null default '',
  contado           integer not null check (contado >= 0),
  separadas         integer not null default 0 check (separadas >= 0),
  saldo_bling       integer not null,
  diferenca         integer generated always as (contado + separadas - saldo_bling) stored,
  status            text not null default 'CONTADA'
    check (status in ('CONTADA','ENVIANDO','FEITA','DESCARTADA')),
  criado_em         timestamptz not null default now(),
  criado_por        text not null,
  resolvido_em      timestamptz,
  resolvido_por     text,
  lancamento_id     text,
  lancamento_erro   text
);
-- Uma diferença, uma correção: só uma contagem viva por produto e local
create unique index contagem_estoque_viva_idx on app.contagem_estoque (deposito_id, id_produto_bling)
  where status in ('CONTADA','ENVIANDO');

create function app.fn_contagem_estoque_trava() returns trigger
language plpgsql as $$
begin
  if old.status in ('FEITA','DESCARTADA') then
    raise exception 'Contagem % não muda mais', old.status;
  end if;
  if new.contado <> old.contado or new.saldo_bling <> old.saldo_bling or new.separadas <> old.separadas
     or new.deposito_id <> old.deposito_id or new.id_produto_bling <> old.id_produto_bling then
    raise exception 'Contagem gravada é imutável: descarte e conte de novo';
  end if;
  return new;
end $$;
create trigger trg_contagem_estoque_trava before update on app.contagem_estoque
  for each row execute function app.fn_contagem_estoque_trava();

alter table app.contagem_estoque enable row level security;
notify pgrst, 'reload schema';
