-- =====================================================================
-- 017_app_premiacao.sql — Premiação variável: plano do mês, equipe, ajustes e fechamento
--
-- O cálculo NÃO mora aqui: é feito das vendas, metas e cotas (premiacao/motor.py). O
-- banco guarda as escolhas do mês e, no fechamento, a foto do que foi pago.
--   premio_ativacao    as regras que valem em competência × unidade × função. Mudar não
--                      apaga: o trigger empilha a versão anterior em `historico`
--   premio_equipe      cargo de cada vendedor e supervisor de cada loja, no mês
--   premio_ajuste      acréscimo ou desconto manual, sempre com motivo
--   premio_fechamento  a folha inteira numa linha só (gravação atômica). FECHADO → PAGO,
--                      ou FECHADO → REABERTO (a versão antiga fica; fecha-se outra)
-- Mês FECHADO ou PAGO trava plano, equipe e ajustes: a trava real é o trigger.
-- `app.usuario.premiacao`: quem vê os valores e fecha o mês (independe do perfil).
-- Spec: docs/requisitos/premiacao-variavel.md
-- COMO APLICAR: python scripts/migrar.py aplicar
-- =====================================================================

create table app.premio_ativacao (
  id             uuid primary key default gen_random_uuid(),
  competencia    text not null check (competencia ~ '^\d{4}-(0[1-9]|1[0-2])$'),
  unidade        text not null,
  funcao         text not null check (funcao in ('vendedor','supervisor')),
  nome           text not null,
  regras         jsonb not null,
  motivo         text not null default '',
  historico      jsonb not null default '[]'::jsonb,
  atualizado_em  timestamptz not null default now(),
  atualizado_por text not null,
  unique (competencia, unidade, funcao)
);

create table app.premio_equipe (
  competencia    text primary key check (competencia ~ '^\d{4}-(0[1-9]|1[0-2])$'),
  dados          jsonb not null,
  atualizado_em  timestamptz not null default now(),
  atualizado_por text not null
);

create table app.premio_ajuste (
  id             uuid primary key default gen_random_uuid(),
  competencia    text not null check (competencia ~ '^\d{4}-(0[1-9]|1[0-2])$'),
  vendedor_id    text not null,
  nome           text not null default '',
  valor          numeric(12,2) not null check (valor <> 0),
  motivo         text not null check (length(trim(motivo)) > 0),
  criado_em      timestamptz not null default now(),
  criado_por     text not null
);
create index premio_ajuste_competencia_idx on app.premio_ajuste (competencia);

create table app.premio_fechamento (
  id             uuid primary key default gen_random_uuid(),
  competencia    text not null check (competencia ~ '^\d{4}-(0[1-9]|1[0-2])$'),
  versao         integer not null check (versao > 0),
  status         text not null default 'FECHADO' check (status in ('FECHADO','PAGO','REABERTO')),
  linhas         jsonb not null,
  foto           jsonb not null,
  total          numeric(12,2) not null,
  lido_em        timestamptz not null,
  fechado_em     timestamptz not null default now(),
  fechado_por    text not null,
  pago_em        timestamptz,
  pago_por       text,
  reaberto_em    timestamptz,
  reaberto_por   text,
  motivo         text not null default '',
  unique (competencia, versao)
);
-- Um fechamento vivo por mês: dois cliques, ou duas pessoas, não pagam em dobro
create unique index premio_fechamento_vivo_idx on app.premio_fechamento (competencia)
  where status in ('FECHADO','PAGO');

create function app.fn_premio_fechamento_trava() returns trigger
language plpgsql as $$
begin
  if tg_op = 'DELETE' then
    raise exception 'Fechamento não se apaga: reabra o mês';
  end if;
  if new.competencia <> old.competencia or new.versao <> old.versao or new.linhas <> old.linhas
     or new.foto <> old.foto or new.total <> old.total or new.lido_em <> old.lido_em
     or new.fechado_em <> old.fechado_em or new.fechado_por <> old.fechado_por then
    raise exception 'Fechamento gravado é imutável: reabra o mês e feche de novo';
  end if;
  if not (old.status = 'FECHADO' and new.status in ('PAGO','REABERTO')) then
    raise exception 'Fechamento % não passa para %', old.status, new.status;
  end if;
  if new.status = 'REABERTO' and length(trim(new.motivo)) = 0 then
    raise exception 'Reabrir o mês exige um motivo';
  end if;
  return new;
end $$;
create trigger trg_premio_fechamento_trava before update or delete on app.premio_fechamento
  for each row execute function app.fn_premio_fechamento_trava();

-- Mês fechado não muda por baixo da folha
create function app.fn_premio_mes_aberto() returns trigger
language plpgsql as $$
declare
  mes text;
begin
  foreach mes in array case tg_op when 'INSERT' then array[new.competencia]
                                  when 'DELETE' then array[old.competencia]
                                  else array[old.competencia, new.competencia] end loop
    if exists (select 1 from app.premio_fechamento f
                where f.competencia = mes and f.status in ('FECHADO','PAGO')) then
      raise exception 'A premiação de % já foi fechada', mes;
    end if;
  end loop;
  if tg_op = 'DELETE' then return old; end if;
  return new;
end $$;
create trigger trg_premio_ativacao_aberto before insert or update or delete on app.premio_ativacao
  for each row execute function app.fn_premio_mes_aberto();
create trigger trg_premio_equipe_aberto before insert or update or delete on app.premio_equipe
  for each row execute function app.fn_premio_mes_aberto();
create trigger trg_premio_ajuste_aberto before insert or update or delete on app.premio_ajuste
  for each row execute function app.fn_premio_mes_aberto();

create function app.fn_premio_ativacao_historico() returns trigger
language plpgsql as $$
begin
  new.historico := old.historico || jsonb_build_object(
    'nome', old.nome, 'regras', old.regras, 'motivo', old.motivo,
    'atualizado_em', old.atualizado_em, 'atualizado_por', old.atualizado_por);
  return new;
end $$;
create trigger trg_premio_ativacao_historico before update on app.premio_ativacao
  for each row execute function app.fn_premio_ativacao_historico();

alter table app.usuario add column if not exists premiacao boolean not null default false;
comment on column app.usuario.premiacao is
  'Vê os valores de premiação e fecha o mês (página Premiação). Independe do perfil.';

alter table app.premio_ativacao   enable row level security;
alter table app.premio_equipe     enable row level security;
alter table app.premio_ajuste     enable row level security;
alter table app.premio_fechamento enable row level security;
notify pgrst, 'reload schema';
