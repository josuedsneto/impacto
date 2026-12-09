# CLAUDE.md

Orientação para o Claude Code (claude.ai/code) neste repositório.

## Visão geral

**Sugarcane / Impacto** é uma plataforma interna de análise de mercado e risco para usinas de açúcar: simulações Monte Carlo, opções, VaR, regressões, ATR e fixações. A interface e os textos são em português.

## Arquitetura

| Parte | Pasta | Tecnologia |
|---|---|---|
| Frontend | `frontend/` | Next.js 16 (App Router), React 19, Tailwind 4, shadcn/ui, Recharts |
| API | `backend/` | FastAPI, NumPy/SciPy, statsmodels, yfinance |
| Banco e login | `supabase/migrations/` | Supabase: Auth (JWT ES256), Postgres com RLS |

- O frontend autentica no Supabase e chama a API com `Authorization: Bearer <token>`. A API valida o JWT localmente (`backend/auth.py`) e usa a service role para o banco.
- Preços históricos passam pelo cache em `backend/market_cache.py` (`get_prices`): tabela `market_prices` + `market_coverage`, buscando no Yahoo só o que falta.
- Rotas do app ficam em `frontend/app/app/<ferramenta>/page.tsx`; o menu está em `frontend/components/layout/AppSidebar.tsx`.
- Specs do refactoring em andamento: `.specs/` (decisões em `.specs/STATE.md`).

## Rodar localmente

```bash
# API (porta 8000) — copie backend/.env.example para backend/.env
cd backend && pip install -r requirements.txt && uvicorn main:app --reload

# Frontend (porta 3000) — copie frontend/.env.example para frontend/.env.local
cd frontend && npm ci && npm run dev
```

## Testes e checagens

```bash
cd backend && pip install pytest==9.1.1 httpx==0.27.2 && pytest tests && python test_calcs.py && python test_mensagens.py   # API, cálculos e mensagens em português
cd frontend && npm test && npm run build && npm run lint
```

O workflow `.github/workflows/ci.yml` (nome `ci`, jobs `backend` e `frontend`) roda esses mesmos comandos em todo pull request e push na `main`.

## Deploy

- **Backend:** Render Free, em `https://impacto-1.onrender.com`, com `render.yaml` (rootDir `backend/`, `uvicorn main:app`, health `/api/health`). Sem auto-deploy: suba pelo painel do Render (Manual Deploy). Free dorme sem uso; a primeira chamada demora.
- **Frontend:** Vercel, pela integração Git. Root Directory `frontend/`. Aponta para a API pela variável `NEXT_PUBLIC_API_URL`.
- **Agendamento:** Supabase pg_cron + pg_net chama `POST /api/jobs/<job>` com header `X-Job-Secret`, pela função `agendador.disparar(caminho)` (segredo `jobs_secret` no Vault).
- Não há deploy por CLI nem por SSH: o CI só testa.

**Não faça push na `main` sem autorização explícita.**

## Convenções

- Volatilidades e taxas que o usuário configura são anuais; as simulações andam em passos diários (divida por √252).
- Endpoints com I/O bloqueante são `def` (não `async def`) para rodar no threadpool do FastAPI.
- Use `supa_client()` de `market_cache.py`; não crie clientes Supabase por requisição.
