"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import { Card } from "@/components/ui/card";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/feedback";
import { rotuloUltimoAcesso } from "@/lib/uso-admin";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

interface LinhaUso {
  id: string;
  email: string;
  usinas: string[];
  ultimo_acesso: string | null;
  telegram: boolean;
  alertas_ativos: number;
  briefing_telegram: boolean;
}

interface RespostaUso {
  totais: {
    usuarios: number;
    ativos_7_dias: number;
    com_telegram: number;
    grupos_telegram: number;
  };
  usuarios: LinhaUso[];
}

const simNao = (v: boolean) => (v ? "Sim" : "Não");

export function UsoAdmin() {
  const [dados, setDados] = useState<RespostaUso | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function fetchUso() {
    setLoading(true);
    setError(null);
    try {
      setDados(await apiFetch<RespostaUso>("/api/admin/uso"));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    fetchUso();
  }, []);

  const totais = dados?.totais;

  return (
    <section className="space-y-6">
      <h2 className="text-xl font-semibold">Uso</h2>

      {error && <ErrorState mensagem={error} onRetry={fetchUso} />}

      {loading && !dados ? (
        <Skeleton className="h-24" />
      ) : totais && (
        <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Card className="p-4">
            <p className="text-sm text-muted-foreground">Usuários</p>
            <p className="text-2xl font-semibold">{totais.usuarios}</p>
          </Card>
          <Card className="p-4">
            <p className="text-sm text-muted-foreground">Ativos nos últimos 7 dias</p>
            <p className="text-2xl font-semibold">{totais.ativos_7_dias}</p>
          </Card>
          <Card className="p-4">
            <p className="text-sm text-muted-foreground">Com Telegram</p>
            <p className="text-2xl font-semibold">{totais.com_telegram}</p>
          </Card>
          <Card className="p-4">
            <p className="text-sm text-muted-foreground">Grupos ligados</p>
            <p className="text-2xl font-semibold">{totais.grupos_telegram}</p>
          </Card>
        </div>
      )}

      {dados && (
        <div className="overflow-x-auto rounded-xl border border-border bg-card">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>E-mail</TableHead>
                <TableHead>Usina</TableHead>
                <TableHead>Último acesso</TableHead>
                <TableHead>Telegram</TableHead>
                <TableHead>Alertas ativos</TableHead>
                <TableHead>Briefing Telegram</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {dados.usuarios.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={6}>
                    <EmptyState mensagem="Nenhum usuário cadastrado." />
                  </TableCell>
                </TableRow>
              ) : (
                dados.usuarios.map((u) => (
                  <TableRow key={u.id}>
                    <TableCell className="text-sm font-medium">{u.email}</TableCell>
                    <TableCell className="text-sm">{u.usinas.join(", ") || "—"}</TableCell>
                    <TableCell className="text-sm text-muted-foreground">{rotuloUltimoAcesso(u.ultimo_acesso)}</TableCell>
                    <TableCell className="text-sm">{simNao(u.telegram)}</TableCell>
                    <TableCell className="text-sm">{u.alertas_ativos}</TableCell>
                    <TableCell className="text-sm">{simNao(u.briefing_telegram)}</TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </div>
      )}
    </section>
  );
}
