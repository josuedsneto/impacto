// Cartão "Comece aqui" da tela Hoje. Some quando os três passos estão feitos.
import Link from "next/link";
import type { PassoComeceAqui } from "@/lib/painel";

export function ComeceAqui({ passos }: { passos: PassoComeceAqui[] }) {
  if (passos.every((p) => p.feito)) return null;
  return (
    <section aria-label="Comece aqui" className="mb-4 rounded-xl border border-border bg-card p-5 text-card-foreground">
      <h2 className="mb-3 text-[13px] font-bold">Comece aqui</h2>
      <ol className="space-y-2">
        {passos.map((p) => (
          <li key={p.id} className="flex items-center justify-between gap-3 text-[13px]">
            <span className={p.feito ? "text-muted-foreground line-through" : undefined}>
              {p.feito ? "✓ " : ""}{p.rotulo}
            </span>
            {!p.feito && (
              <Link href={p.href} className="text-xs font-semibold text-primary hover:underline">Fazer agora</Link>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}
