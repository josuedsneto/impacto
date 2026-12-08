-- Bot do Telegram em grupos: grupo ligado a uma usina e alertas do grupo. Só o backend (service role) lê e grava.
CREATE TABLE IF NOT EXISTS public.telegram_grupos (
  chat_id        bigint PRIMARY KEY,
  usina_id       uuid NOT NULL REFERENCES public.usinas ON DELETE CASCADE,
  vinculado_por  uuid REFERENCES auth.users ON DELETE SET NULL,
  created_at     timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE public.telegram_grupos ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.telegram_grupos FROM anon, authenticated;

-- Nula = alerta pessoal. O usuário grava em alert_rules direto (RLS): o backend confere a usina antes de enviar.
ALTER TABLE public.alert_rules ADD COLUMN IF NOT EXISTS grupo_chat_id bigint
  REFERENCES public.telegram_grupos (chat_id) ON DELETE CASCADE ON UPDATE CASCADE;

CREATE INDEX IF NOT EXISTS idx_alert_rules_grupo_chat_id ON public.alert_rules (grupo_chat_id);
