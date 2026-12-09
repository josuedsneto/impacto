"""Agendador único: só o pg_cron agenda; os workflows ficam para disparo manual, sem reenviar POST. Sem rede."""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
SQL = (RAIZ / "supabase/migrations/20261211000002_agendador.sql").read_text(encoding="utf-8")
JOBS = {
    "impacto-briefing": ("2 11 * * 1-5", "briefing"),
    "impacto-pregao": ("11,41 12-20 * * 1-5", "alertas?tipos=preco_cruza,variacao_diaria"),
    "impacto-alertas": ("2 22 * * 1-5", "alertas"),
    "impacto-semana": ("32 22 * * 5", "resumo-semanal"),
    "impacto-aquecer": ("5 10 * * 1-5", "aquecer-cache"),
}


def test_migration_agenda_cada_job_numa_rota_que_existe(api):
    agendados = dict(re.findall(r"cron\.schedule\('([\w-]+)', '([^']+)'", SQL))
    assert agendados == {"impacto-acordar": "*/10 10-23 * * 1-5", **{n: s for n, (s, _) in JOBS.items()}}
    rotas = {r.path for r in api.app.routes}
    for nome, (_, caminho) in JOBS.items():
        assert f"agendador.disparar('{caminho}')" in SQL
        assert f"/api/jobs/{caminho.split('?')[0]}" in rotas
    assert "/api/health" in rotas


def test_migration_e_idempotente_e_sem_segredo():
    desagendados = re.search(r"cron\.unschedule\(jobname\) FROM cron\.job\s+WHERE jobname IN \(([^)]+)\)", SQL)
    nomes = re.findall(r"cron\.schedule\('([\w-]+)'", SQL)
    assert set(re.findall(r"'([\w-]+)'", desagendados.group(1))) == set(nomes)
    assert SQL.index("cron.unschedule") < SQL.index("cron.schedule(")
    assert "IF NOT EXISTS" in SQL and "CREATE OR REPLACE FUNCTION agendador.disparar" in SQL
    assert "name = 'jobs_secret'" in SQL and "vault.create_secret('<" in SQL  # só o nome, nunca o valor


def test_workflows_so_manuais_e_sem_retry():
    for nome in ("alertas.yml", "alertas-pregao.yml"):
        yml = (RAIZ / ".github/workflows" / nome).read_text(encoding="utf-8")
        assert "workflow_dispatch" in yml and "schedule" not in yml and "--retry" not in yml
    assert not (RAIZ / "frontend/vercel.json").exists() and not (RAIZ / "frontend/app/api/cron").exists()
