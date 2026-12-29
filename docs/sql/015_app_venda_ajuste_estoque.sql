-- =====================================================================
-- 015_app_venda_ajuste_estoque.sql — Correção do estoque de venda na loja errada
--
-- Venda de Natal digitada em Mossoró baixa o estoque de Mossoró no Bling. O Daily
-- corrige com um AJUSTE (transferência comum, 011/012): saída na loja certa,
-- entrada na loja em que foi digitada. Esta tabela liga cada PEDIDO ao ajuste.
--
-- O unique é a trava: lançamento no Bling não se apaga, então o mesmo pedido
-- nunca pode ser corrigido duas vezes, nem com duas telas abertas.
-- Ajuste cancelado (antes de lançar) solta os pedidos.
-- COMO APLICAR: python scripts/migrar.py aplicar
-- =====================================================================

create table app.venda_ajuste_estoque (
  id                uuid primary key default gen_random_uuid(),
  id_pedido_bling   text not null unique,
  transferencia_id  uuid not null references app.transferencia(id) on delete cascade,
  criado_em         timestamptz not null default now(),
  criado_por        text not null
);
create index venda_ajuste_estoque_transferencia_idx on app.venda_ajuste_estoque (transferencia_id);
alter table app.venda_ajuste_estoque enable row level security;

create function app.fn_venda_ajuste_solta() returns trigger
language plpgsql as $$
begin
  delete from app.venda_ajuste_estoque where transferencia_id = new.id;
  return null;
end $$;

create trigger trg_venda_ajuste_solta
  after update of status on app.transferencia
  for each row when (new.status = 'CANCELADA' and old.status <> 'CANCELADA')
  execute function app.fn_venda_ajuste_solta();
