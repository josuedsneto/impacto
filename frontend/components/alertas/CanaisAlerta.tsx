"use client";

import { useEffect, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/lib/api";
import { createClient } from "@/lib/supabase/client";
import { formatDate } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

const CANAIS_BRIEFING = [
  { coluna: "briefing_email", rotulo: "Receber briefing diário por e-mail" },
  { coluna: "briefing_telegram", rotulo: "Receber briefing diário por Telegram" },
] as const;
type PrefsBriefing = Record<(typeof CANAIS_BRIEFING)[number]["coluna"], boolean>;

/** Interruptores do briefing diário (BRF-01). RLS garante que só a linha do próprio usuário é lida e gravada. */
export function BriefingToggle({ telegramVinculado }: { telegramVinculado: boolean }) {
  const [prefs, setPrefs] = useState<PrefsBriefing | null>(null);
  const [falhou, setFalhou] = useState(false);
  const [salvando, setSalvando] = useState(false);

  useEffect(() => {
    async function ler() {
      const supa = createClient();
      const { data } = await supa.auth.getUser();
      if (!data.user) return setFalhou(true);
      // "*": se a coluna do Telegram ainda não existir, a preferência do e-mail continua sendo lida.
      const { data: linha, error } = await supa
        .from("preferencias_usuario")
        .select("*")
        .eq("user_id", data.user.id)
        .maybeSingle();
      if (error) return setFalhou(true);
      setPrefs({
        briefing_email: Boolean(linha?.briefing_email),
        briefing_telegram: Boolean(linha?.briefing_telegram),
      });
    }
    ler().catch(() => setFalhou(true));
  }, []);

  async function alternar(coluna: keyof PrefsBriefing, novo: boolean) {
    setSalvando(true);
    const supa = createClient();
    const { data } = await supa.auth.getUser();
    if (!data.user) {
      toast.error("Entre de novo para alterar esta opção.");
      setSalvando(false);
      return;
    }
    // Só a coluna alterada: o upsert preserva o outro interruptor.
    const { error } = await supa
      .from("preferencias_usuario")
      .upsert({ user_id: data.user.id, [coluna]: novo, updated_at: new Date().toISOString() });
    if (error) {
      toast.error("Não foi possível salvar. Tente novamente.");
    } else {
      setPrefs((p) => p && { ...p, [coluna]: novo });
      toast.success(novo ? "Briefing diário ativado." : "Briefing diário desativado.");
    }
    setSalvando(false);
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Briefing diário</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {falhou && (
          <span className="text-sm text-muted-foreground">Não foi possível carregar suas preferências. Recarregue a página.</span>
        )}
        {!falhou && CANAIS_BRIEFING.map(({ coluna, rotulo }) => {
          const ativo = prefs?.[coluna] ?? false;
          const semVinculo = coluna === "briefing_telegram" && !telegramVinculado && !ativo;
          return (
            <label key={coluna} className="flex items-center justify-between gap-4">
              <span className="text-sm">
                {rotulo}
                {prefs && semVinculo && (
                  <span className="block text-xs text-muted-foreground">Vincule o Telegram nesta página para ativar.</span>
                )}
              </span>
              <input
                type="checkbox"
                role="switch"
                aria-label={rotulo}
                checked={ativo}
                disabled={prefs === null || salvando || semVinculo}
                onChange={(ev) => alternar(coluna, ev.target.checked)}
                className="size-4 accent-current"
              />
            </label>
          );
        })}
        <p className="text-xs text-muted-foreground">
          Chega em dias úteis, de manhã, até por volta das 8h30 (horário de Brasília). Traz cotação do açúcar e do dólar, expectativas do Focus, as principais notícias e os alertas do último pregão.
        </p>
      </CardContent>
    </Card>
  );
}

interface StatusTelegram {
  disponivel: boolean;
  vinculado: boolean;
  username: string | null;
}

const INTERVALO_VERIFICACAO_MS = 3000;
const MAX_VERIFICACOES = 40; // 40 × 3 s = 2 min

/** Vínculo do Telegram por código (ALE-09). `onMudou` avisa a tela para atualizar as opções de canal. */
export function TelegramVinculo({ onMudou }: { onMudou: (vinculado: boolean) => void }) {
  const [status, setStatus] = useState<StatusTelegram | null>(null);
  const [codigo, setCodigo] = useState<{ codigo: string; expira_em: string } | null>(null);

  useEffect(() => {
    apiFetch<StatusTelegram>("/api/telegram/status")
      .then((s) => {
        setStatus(s);
        onMudou(s.vinculado);
      })
      .catch(() => setStatus({ disponivel: false, vinculado: false, username: null }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Depois de gerar o código, confere o vínculo sozinho por até 2 min. Limpa ao desmontar.
  useEffect(() => {
    if (!codigo) return;
    let tentativas = 0;
    const id = setInterval(async () => {
      tentativas += 1;
      if (tentativas > MAX_VERIFICACOES) return clearInterval(id);
      try {
        const s = await apiFetch<StatusTelegram>("/api/telegram/status");
        if (!s.vinculado) return;
        clearInterval(id);
        setStatus(s);
        onMudou(true);
        toast.success("Telegram ligado.");
      } catch {
        // falha pontual: tenta de novo no próximo ciclo
      }
    }, INTERVALO_VERIFICACAO_MS);
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [codigo]);

  async function gerar() {
    try {
      setCodigo(await apiFetch<{ codigo: string; expira_em: string }>("/api/telegram/codigo", { method: "POST" }));
    } catch (e) {
      toast.error((e as Error).message);
    }
  }

  async function verificar() {
    try {
      const s = await apiFetch<StatusTelegram>("/api/telegram/status");
      setStatus(s);
      onMudou(s.vinculado);
      if (!s.vinculado) toast.message("Ainda não vinculado. Confira se enviou /start com o código.");
    } catch (e) {
      toast.error((e as Error).message);
    }
  }

  async function desvincular() {
    try {
      await apiFetch("/api/telegram/vinculo", { method: "DELETE" });
      setStatus((s) => (s ? { ...s, vinculado: false } : s));
      setCodigo(null);
      onMudou(false);
      toast.success("Telegram desvinculado.");
    } catch (e) {
      toast.error((e as Error).message);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Telegram</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3 text-sm">
        {status === null && <span className="text-muted-foreground">Carregando…</span>}
        {status && !status.disponivel && (
          <span className="text-muted-foreground">Indisponível: o bot do Telegram ainda não está configurado no servidor.</span>
        )}
        {status?.disponivel && status.vinculado && (
          <>
            <span>Telegram ligado. Alertas com canal Telegram chegam no chat do bot.</span>
            <Button variant="outline" size="sm" className="w-fit" onClick={desvincular}>Desvincular</Button>
          </>
        )}
        {status?.disponivel && !status.vinculado && (
          <>
            <span className="text-muted-foreground">
              Gere um código e envie <strong>/start CÓDIGO</strong> em conversa privada com o bot.
            </span>
            {codigo ? (
              <span>
                Seu código: <strong className="font-mono">{codigo.codigo}</strong>
                <span className="block text-xs text-muted-foreground">Válido até {formatDate(codigo.expira_em)}. Use uma vez.</span>
              </span>
            ) : null}
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" size="sm" onClick={gerar}>
                {codigo ? "Gerar outro código" : "Gerar código"}
              </Button>
              {codigo && status.username && (
                <Button asChild size="sm">
                  <a
                    href={`https://t.me/${status.username}?start=${codigo.codigo}`}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    Abrir no Telegram
                  </a>
                </Button>
              )}
              {codigo && <Button variant="ghost" size="sm" onClick={verificar}>Já enviei o código</Button>}
            </div>
            {codigo && <span className="text-xs text-muted-foreground">Vamos conferir sozinhos a cada 3 segundos, por 2 minutos.</span>}
          </>
        )}
      </CardContent>
    </Card>
  );
}
