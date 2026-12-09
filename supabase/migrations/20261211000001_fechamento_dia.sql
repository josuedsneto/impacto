-- Fechamento do dia pelo Telegram: dia do último envio (o job reserva o dia antes de enviar).
ALTER TABLE public.preferencias_usuario ADD COLUMN IF NOT EXISTS fechamento_ultimo_envio date;

-- 21h32 UTC = 18h32 em Brasília, de segunda a sexta. O job pula feriados do pregão.
DO $$
BEGIN
  PERFORM cron.unschedule('impacto-fechamento');
EXCEPTION WHEN OTHERS THEN NULL;
END $$;
select cron.schedule('impacto-fechamento', '32 21 * * 1-5', $$select agendador.disparar('fechamento')$$);
