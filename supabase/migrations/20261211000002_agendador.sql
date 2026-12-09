-- Agendador único: pg_cron + pg_net chamam POST /api/jobs/<job> no Render com o header X-Job-Secret.
-- Versiona o que já foi configurado à mão em produção. Idempotente: pode rodar de novo sem erro nem jobs duplicados.
-- O segredo NÃO fica aqui: crie uma vez no Vault com
--   select vault.create_secret('<valor de JOBS_SECRET>', 'jobs_secret');
-- Horários em UTC (Brasília = UTC-3).

CREATE EXTENSION IF NOT EXISTS pg_cron;
CREATE EXTENSION IF NOT EXISTS pg_net;

CREATE SCHEMA IF NOT EXISTS agendador;
REVOKE ALL ON SCHEMA agendador FROM public, anon, authenticated;

CREATE OR REPLACE FUNCTION agendador.disparar(caminho text) RETURNS bigint
LANGUAGE sql
SET search_path = ''
AS $$
  SELECT net.http_post(
    url := 'https://impacto-1.onrender.com/api/jobs/' || caminho,
    body := '{}'::jsonb,
    headers := jsonb_build_object(
      'Content-Type', 'application/json',
      'X-Job-Secret', (SELECT decrypted_secret FROM vault.decrypted_secrets WHERE name = 'jobs_secret')
    ),
    timeout_milliseconds := 240000
  );
$$;

-- Desagenda pelo nome antes de agendar: rodar de novo não duplica.
SELECT cron.unschedule(jobname) FROM cron.job
WHERE jobname IN ('impacto-acordar', 'impacto-briefing', 'impacto-pregao', 'impacto-alertas', 'impacto-semana', 'impacto-aquecer');

-- Acorda o Render Free durante o dia útil, para os jobs não esperarem o boot.
SELECT cron.schedule('impacto-acordar', '*/10 10-23 * * 1-5',
  $$SELECT net.http_get(url := 'https://impacto-1.onrender.com/api/health', timeout_milliseconds := 120000)$$);
-- 8h02 de Brasília: briefing.
SELECT cron.schedule('impacto-briefing', '2 11 * * 1-5', $$SELECT agendador.disparar('briefing')$$);
-- Pregão, a cada 30 min das 9h11 às 17h41 de Brasília: só alertas que dependem do preço do dia.
SELECT cron.schedule('impacto-pregao', '11,41 12-20 * * 1-5',
  $$SELECT agendador.disparar('alertas?tipos=preco_cruza,variacao_diaria')$$);
-- 19h02 de Brasília, depois do fechamento: todos os alertas.
SELECT cron.schedule('impacto-alertas', '2 22 * * 1-5', $$SELECT agendador.disparar('alertas')$$);
-- Sexta, 19h32 de Brasília: resumo semanal.
SELECT cron.schedule('impacto-semana', '32 22 * * 5', $$SELECT agendador.disparar('resumo-semanal')$$);

-- Preenche o cache de preços logo depois do primeiro ping (7h05 BRT).
SELECT cron.schedule('impacto-aquecer', '5 10 * * 1-5', $$SELECT agendador.disparar('aquecer-cache')$$);
