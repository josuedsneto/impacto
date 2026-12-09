-- Briefing diário nos grupos do Telegram: dia do último envio, para não repetir no mesmo dia.
ALTER TABLE public.telegram_grupos ADD COLUMN IF NOT EXISTS briefing_ultimo_envio date;
