-- 013 — Com que objetivo o lote foi calculado ("Cobertura de 3 dias", "Encher gavetas").
-- Só informação para quem abre a transferência; nenhuma regra depende dela.
alter table app.transferencia add column if not exists modo text;
notify pgrst, 'reload schema';
