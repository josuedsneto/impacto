-- Botão "Silenciar hoje" do Telegram: dia (Brasília) em que os alertas do usuário não são enviados.
ALTER TABLE public.preferencias_usuario ADD COLUMN IF NOT EXISTS alertas_silenciados_dia date;
