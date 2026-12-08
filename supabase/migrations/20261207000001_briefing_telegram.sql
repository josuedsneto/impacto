-- Briefing diário pelo Telegram: opt-in e dia do último envio, separados dos do e-mail.
ALTER TABLE public.preferencias_usuario ADD COLUMN IF NOT EXISTS briefing_telegram boolean NOT NULL DEFAULT false;
ALTER TABLE public.preferencias_usuario ADD COLUMN IF NOT EXISTS briefing_telegram_ultimo_envio date;
