-- =====================================================================
-- 012_app_transferencia_recebimento.sql — Recebimento, divergências e ajustes
--
-- O Bling é movimentado quando a ORIGEM finaliza (011). O ok de quem recebe é
-- gestão interna: `recebimento` PENDENTE → RECEBIDA. O que chegou diferente vira
-- uma PENDÊNCIA, que outra pessoa decide; a decisão pode gerar um AJUSTE, que é
-- uma transferência comum ligada à original (`vinculo_id`).
--
-- PERDA só tem saída: a peça some do estoque do destino e não entra em lugar nenhum.
-- COMO APLICAR: python scripts/migrar.py aplicar
-- =====================================================================

alter table app.transferencia
  add column tipo text not null default 'REPOSICAO'
    check (tipo in ('REPOSICAO','RECOLHIMENTO','AVULSA','AJUSTE','PERDA')),
  add column vinculo_id uuid references app.transferencia(id),
  add column recebimento text not null default 'PENDENTE'
    check (recebimento in ('PENDENTE','RECEBIDA','NAO_SE_APLICA')),
  add column recebida_em timestamptz,
  add column recebida_por text,
  add column recebimento_obs text,
  add column recebimento_rascunho jsonb;     -- o que a loja já digitou e ainda não confirmou

-- O teste real de 1 peça (ida e volta, 22/12/2026) não espera recebimento
update app.transferencia set recebimento = 'NAO_SE_APLICA' where criado_por = 'teste do Hub';

create table app.transferencia_pendencia (
  id                uuid primary key default gen_random_uuid(),
  transferencia_id  uuid not null references app.transferencia(id),
  id_produto_bling  text not null,
  sku               text not null,
  produto           text not null default '',
  modelo            text not null default '',
  tamanho           text not null default '',
  colegio           text not null default '',
  motivo            text not null check (motivo in ('FALTOU','SOBROU','DEFEITO')),
  quantidade        integer not null check (quantidade > 0),
  status            text not null default 'ABERTA' check (status in ('ABERTA','RESOLVIDA')),
  resolucao         text,
  resolvida_em      timestamptz,
  resolvida_por     text,
  ajuste_id         uuid references app.transferencia(id),
  criado_em         timestamptz not null default now(),
  criado_por        text not null,
  unique (transferencia_id, id_produto_bling, motivo)
);
create index transferencia_pendencia_status_idx on app.transferencia_pendencia (status);
alter table app.transferencia_pendencia enable row level security;

create or replace function app.fn_transferencia_trava() returns trigger
language plpgsql as $$
begin
  if new.recebimento <> old.recebimento and
     (old.recebimento = 'NAO_SE_APLICA' or old.status <> 'FINALIZADA') then
    raise exception 'Só se recebe transferência finalizada';
  end if;
  if new.status = old.status then return new; end if;
  if old.status in ('FINALIZADA','CANCELADA') then
    raise exception 'Transferência % não muda mais', old.status;
  end if;
  if new.status = 'FINALIZADA' then
    if old.status <> 'LANCANDO' or exists (
         select 1 from app.transferencia_item i
          where i.transferencia_id = new.id
            and coalesce(i.quantidade_separada, i.quantidade_pedida) > 0
            and (case when new.tipo = 'PERDA' then i.saida_estado else i.entrada_estado end) <> 'FEITA') then
      raise exception 'Só finaliza com todos os lançamentos feitos';
    end if;
  elsif old.status = 'LANCANDO' then
    if new.status <> 'SEPARADA' or exists (
         select 1 from app.transferencia_item i
          where i.transferencia_id = new.id and i.saida_estado <> 'PENDENTE') then
      raise exception 'Já há lançamento no Bling: só resta concluir';
    end if;
  end if;
  -- Ajuste cancelado: a decisão não aconteceu, a divergência volta a esperar
  if new.status = 'CANCELADA' then
    update app.transferencia_pendencia
       set status = 'ABERTA', resolucao = null, resolvida_em = null, resolvida_por = null, ajuste_id = null
     where ajuste_id = new.id;
  end if;
  return new;
end $$;

-- Perfil de quem só confirma o que chegou na loja
alter table app.usuario drop constraint if exists usuario_role_check;
alter table app.usuario add constraint usuario_role_check
  check (role in ('admin','supervisor','vendedor','estoque','loja'));
