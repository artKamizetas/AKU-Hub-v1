-- 014 — Onde cada pessoa trabalha: "CD" ou o nome da loja (depositos.lojas[].nome).
-- Vazio = vê e age em todos os locais. Quem tem local só vê, em Transferências, o que
-- sai de lá ou chega lá, e só recebe o que chega no próprio local.
alter table app.usuario add column if not exists local text not null default '';
notify pgrst, 'reload schema';
