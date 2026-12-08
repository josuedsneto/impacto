-- Resumo semanal pelo Telegram: dia do último envio (o job reserva o dia antes de enviar).
ALTER TABLE public.preferencias_usuario ADD COLUMN IF NOT EXISTS resumo_semanal_ultimo_envio date;
