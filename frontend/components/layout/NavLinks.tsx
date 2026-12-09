"use client";

import { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";

const NAV_SECTIONS = [
  {
    label: "Hoje",
    items: [
      { href: "/app/dashboard", label: "Hoje" },
      { href: "/app/posicoes", label: "Posições da safra" },
      { href: "/app/alertas", label: "Alertas" },
      { href: "/app/mercado", label: "Mercado" },
      { href: "/app/cambio", label: "Câmbio (USD/BRL)" },
      { href: "/app/noticias", label: "Notícias" },
      { href: "/app/focus", label: "Boletim Focus" },
    ],
  },
  {
    label: "Minha safra",
    items: [
      { href: "/app/risco-conjunto", label: "Receita em R$ (açúcar × dólar)" },
      { href: "/app/hedge-cambial", label: "Hedge cambial" },
      { href: "/app/breakeven", label: "Preço de equilíbrio do açúcar (R$/saca)" },
      { href: "/app/breakeven-safra", label: "Ponto de equilíbrio da safra (EBITDA zero)" },
      { href: "/app/risco", label: "Risco do EBITDA" },
      { href: "/app/metas", label: "Metas" },
      { href: "/app/atr", label: "ATR da usina" },
    ],
  },
  {
    label: "Simular",
    items: [
      { href: "/app/simulation", label: "Simulação de preços (Monte Carlo)" },
      { href: "/app/options", label: "Opções" },
      { href: "/app/var", label: "Perda máxima (VaR)" },
      { href: "/app/stress", label: "Teste de estresse" },
    ],
  },
];

// Modelos redundantes ou técnicos: recolhidos por padrão.
const AVANCADO = {
  label: "Avançado",
  items: [
    { href: "/app/jump-diffusion", label: "Simulação com saltos" },
    { href: "/app/arima", label: "Projeção de preço" },
    { href: "/app/regressao-acucar", label: "Modelo do açúcar" },
    { href: "/app/regressao-dolar", label: "Modelo do dólar" },
    { href: "/app/volatilidade", label: "Volatilidade" },
  ],
};

const CONTA = [
  { href: "/app/analises", label: "Minhas análises" },
  { href: "/app/params", label: "Parâmetros" },
  { href: "/app/glossario", label: "Glossário" },
];

function NavLink({ href, label, onNavigate }: { href: string; label: string; onNavigate?: () => void }) {
  const active = usePathname() === href;
  return (
    <Link
      href={href}
      onClick={onNavigate}
      aria-current={active ? "page" : undefined}
      className={cn(
        "flex items-center gap-2.5 border-l-2 px-5 py-2 text-[13px] outline-none transition-colors focus-visible:bg-sidebar-accent",
        active
          ? "border-sidebar-primary bg-sidebar-accent font-medium text-sidebar-accent-foreground"
          : "border-transparent text-sidebar-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground"
      )}
    >
      <span
        aria-hidden
        className={cn("size-[5px] shrink-0 rounded-full", active ? "bg-sidebar-primary" : "bg-current opacity-50")}
      />
      {label}
    </Link>
  );
}

/** Grupo recolhido por padrão; abre sozinho se a rota atual estiver nele. */
function GrupoRecolhido({ label, items, onNavigate }: typeof AVANCADO & { onNavigate?: () => void }) {
  const pathname = usePathname();
  const temAtiva = items.some((i) => i.href === pathname);
  const [aberto, setAberto] = useState(temAtiva);
  const painelId = "nav-grupo-avancado";
  return (
    <div>
      <button
        type="button"
        onClick={() => setAberto((v) => !v)}
        aria-expanded={aberto}
        aria-controls={painelId}
        className="flex w-full items-center justify-between px-5 pb-1.5 pt-[18px] text-[10px] font-semibold uppercase tracking-[1.5px] text-sidebar-muted outline-none focus-visible:text-sidebar-accent-foreground"
      >
        {label}
        <ChevronDown aria-hidden className={cn("size-3.5 transition-transform", aberto && "rotate-180")} />
      </button>
      {aberto && (
        <div id={painelId}>
          {items.map(({ href, label }) => (
            <NavLink key={href} href={href} label={label} onNavigate={onNavigate} />
          ))}
        </div>
      )}
    </div>
  );
}

/** Links do app, usados no menu lateral fixo e na gaveta do celular. */
export function NavLinks({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <nav aria-label="Ferramentas" className="pb-6">
      {NAV_SECTIONS.map((section) => (
        <div key={section.label}>
          <p className="px-5 pb-1.5 pt-[18px] text-[10px] font-semibold uppercase tracking-[1.5px] text-sidebar-muted">
            {section.label}
          </p>
          {section.items.map(({ href, label }) => (
            <NavLink key={href} href={href} label={label} onNavigate={onNavigate} />
          ))}
        </div>
      ))}
      <GrupoRecolhido {...AVANCADO} onNavigate={onNavigate} />
      <div>
        <p className="px-5 pb-1.5 pt-[18px] text-[10px] font-semibold uppercase tracking-[1.5px] text-sidebar-muted">
          Conta
        </p>
        {CONTA.map(({ href, label }) => (
          <NavLink key={href} href={href} label={label} onNavigate={onNavigate} />
        ))}
      </div>
    </nav>
  );
}

/** Marca do app no topo do menu. */
export function Marca() {
  return (
    <div className="border-b border-sidebar-border px-5 py-[22px]">
      <p className="text-[15px] font-extrabold tracking-[2.5px] text-sidebar-accent-foreground">SUGARCANE</p>
      <p className="mt-0.5 text-[10px] tracking-[1px] text-sidebar-muted">Análise de Mercado</p>
    </div>
  );
}
