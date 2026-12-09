-- alert_rules: criar e alterar só pela API (service role), que valida params. O frontend não grava direto,
-- e grupo_chat_id só é gravado pelo backend (bot do Telegram). Leitura e exclusão continuam pela RLS.
DROP POLICY IF EXISTS "alert_rules: insert own" ON public.alert_rules;
DROP POLICY IF EXISTS "alert_rules: update own" ON public.alert_rules;
REVOKE INSERT, UPDATE ON TABLE public.alert_rules FROM anon, authenticated;

COMMENT ON COLUMN public.alert_rules.grupo_chat_id IS 'Nula = alerta pessoal. Gravada só pelo backend (bot do Telegram).';
