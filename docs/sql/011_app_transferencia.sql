-- =====================================================================
-- 011_app_transferencia.sql — Transferências entre depósitos (CD → loja)
--
-- A fila da Logística só sugeria; não havia registro do que foi separado nem
-- reserva do que já estava a caminho. Uma transferência = um cabeçalho + os
-- SKUs, com o caminho:
--   RASCUNHO      ajusta quantidades        (quantidade_pedida editável)
--   EM_SEPARACAO  o CD separa e confere     (quantidade_separada editável)
--   SEPARADA      conferida, nada editável  (volta a EM_SEPARACAO se preciso)
--   LANCANDO      o Hub está lançando no Bling, SKU a SKU (só avança)
--   FINALIZADA    todas as saídas e entradas lançadas no Bling
--   CANCELADA     só antes de finalizar
--
-- `quantidade_separada` nula = ainda não conferida (vale a pedida).
-- `estoque_origem` é o retrato do saldo no momento em que o item entrou.
--
-- O Bling não tem transferência: são DOIS lançamentos por SKU (saída e entrada),
-- que não se apagam. Cada um é anotado ENVIANDO antes do envio e FEITA depois;
-- quem ficou em ENVIANDO pode ou não ter chegado lá, e só uma pessoa decide.
--
-- Grants: herdados do 001. RLS ligado sem policy, como em app.usuario.
-- COMO APLICAR: python scripts/migrar.py aplicar
-- =====================================================================

create table app.transferencia (
  id                   uuid primary key default gen_random_uuid(),
  numero               bigint generated always as identity unique,
  origem               text not null,
  origem_deposito_id   text not null,
  destino              text not null,
  destino_deposito_id  text not null,
  status               text not null default 'RASCUNHO'
    check (status in ('RASCUNHO','EM_SEPARACAO','SEPARADA','LANCANDO','FINALIZADA','CANCELADA')),
  criado_em            timestamptz not null default now(),
  criado_por           text not null,
  atualizado_em        timestamptz not null default now(),
  atualizado_por       text not null,
  separada_em          timestamptz,
  separada_por         text,
  finalizada_em        timestamptz,
  finalizada_por       text,
  check (origem_deposito_id <> destino_deposito_id)
);

create index transferencia_status_idx on app.transferencia (status);

create table app.transferencia_item (
  id                   uuid primary key default gen_random_uuid(),
  transferencia_id     uuid not null references app.transferencia(id) on delete cascade,
  id_produto_bling     text not null,
  sku                  text not null,
  produto              text not null default '',
  modelo               text not null default '',
  tamanho              text not null default '',
  colegio              text not null default '',
  origem_item          text not null default 'SUGESTAO' check (origem_item in ('SUGESTAO','MANUAL')),
  quantidade_sugerida  integer not null default 0 check (quantidade_sugerida >= 0),
  quantidade_pedida    integer not null check (quantidade_pedida >= 0),
  quantidade_separada  integer check (quantidade_separada >= 0),
  estoque_origem       integer,
  saida_estado         text not null default 'PENDENTE' check (saida_estado in ('PENDENTE','ENVIANDO','FEITA')),
  saida_id             text,
  saida_em             timestamptz,
  entrada_estado       text not null default 'PENDENTE' check (entrada_estado in ('PENDENTE','ENVIANDO','FEITA')),
  entrada_id           text,
  entrada_em           timestamptz,
  lancamento_erro      text,
  check (entrada_estado = 'PENDENTE' or saida_estado = 'FEITA'),
  unique (transferencia_id, id_produto_bling)
);

-- A trava real da edição: o que pode mudar depende do status do cabeçalho.
create function app.fn_transferencia_item_trava() returns trigger
language plpgsql as $$
declare
  st text;
begin
  select status into st from app.transferencia
   where id = coalesce(new.transferencia_id, old.transferencia_id);

  if tg_op = 'DELETE' then
    -- st nulo = cascata do cabeçalho já apagado
    if st is null or st = 'RASCUNHO' then return old; end if;
    raise exception 'Item de transferência % não pode ser apagado', st;
  end if;

  if tg_op = 'INSERT' then
    if st = 'RASCUNHO' then return new; end if;
    raise exception 'Transferência % não aceita item novo', st;
  end if;

  if new.transferencia_id <> old.transferencia_id
     or new.id_produto_bling <> old.id_produto_bling
     or new.sku <> old.sku
     or new.quantidade_sugerida <> old.quantidade_sugerida then
    raise exception 'Identidade e sugestão do item são imutáveis';
  end if;
  if new.quantidade_pedida <> old.quantidade_pedida and st <> 'RASCUNHO' then
    raise exception 'Quantidade pedida só muda em RASCUNHO (está %)', st;
  end if;
  if new.quantidade_separada is distinct from old.quantidade_separada
     and st <> 'EM_SEPARACAO' then
    raise exception 'Quantidade separada só muda em EM_SEPARACAO (está %)', st;
  end if;
  if new.saida_estado <> old.saida_estado or new.entrada_estado <> old.entrada_estado then
    if st <> 'LANCANDO' then
      raise exception 'Lançamento só muda em LANCANDO (está %)', st;
    end if;
    if (old.saida_estado = 'FEITA' and new.saida_estado <> 'FEITA')
       or (old.entrada_estado = 'FEITA' and new.entrada_estado <> 'FEITA') then
      raise exception 'Lançamento feito não volta atrás';
    end if;
  end if;
  return new;
end $$;

create trigger trg_transferencia_item_trava
  before insert or update or delete on app.transferencia_item
  for each row execute function app.fn_transferencia_item_trava();

-- O cabeçalho não pode mentir sobre o que já foi ao Bling.
create function app.fn_transferencia_trava() returns trigger
language plpgsql as $$
begin
  if new.status = old.status then return new; end if;
  if old.status in ('FINALIZADA','CANCELADA') then
    raise exception 'Transferência % não muda mais', old.status;
  end if;
  if new.status = 'FINALIZADA' then
    if old.status <> 'LANCANDO' or exists (
         select 1 from app.transferencia_item i
          where i.transferencia_id = new.id
            and coalesce(i.quantidade_separada, i.quantidade_pedida) > 0
            and i.entrada_estado <> 'FEITA') then
      raise exception 'Só finaliza com todos os lançamentos feitos';
    end if;
  elsif old.status = 'LANCANDO' then
    if new.status <> 'SEPARADA' or exists (
         select 1 from app.transferencia_item i
          where i.transferencia_id = new.id and i.saida_estado <> 'PENDENTE') then
      raise exception 'Já há lançamento no Bling: só resta concluir';
    end if;
  end if;
  return new;
end $$;

create trigger trg_transferencia_trava
  before update on app.transferencia
  for each row execute function app.fn_transferencia_trava();

alter table app.transferencia enable row level security;
alter table app.transferencia_item enable row level security;
