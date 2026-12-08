// Nome e unidade de cada ativo, para a tela nunca mostrar só o código do Yahoo (LING-05).
// Espelho: backend/routers/jobs.py (TICKERS_AQUECIMENTO). Mantenha as duas listas iguais.

export interface Ativo {
  nome: string;
  unidade: string;
}

export const ATIVOS: Record<string, Ativo> = {
  "SB=F": { nome: "Açúcar NY nº 11", unidade: "¢/lb" },
  "USDBRL=X": { nome: "Dólar (USD/BRL)", unidade: "R$/US$" },
  "CL=F": { nome: "Petróleo WTI", unidade: "US$/barril" },
};

// Ativos que a tela de Alertas oferece além dos de ATIVOS (que são usados em outras telas e não mudam).
// Espelho: backend/alertas.py (NOME_ATIVO). Mantenha as duas listas iguais.
export const ATIVOS_ALERTA: Record<string, Ativo> = {
  ...ATIVOS,
  "BZ=F": { nome: "Petróleo Brent", unidade: "US$/barril" },
  "NG=F": { nome: "Gás natural", unidade: "US$/MMBtu" },
  "ZC=F": { nome: "Milho", unidade: "¢/bushel" },
  "KC=F": { nome: "Café arábica", unidade: "¢/lb" },
  "CT=F": { nome: "Algodão", unidade: "¢/lb" },
  "EURBRL=X": { nome: "Euro (EUR/BRL)", unidade: "R$/€" },
  "SMTO3.SA": { nome: "São Martinho (SMTO3)", unidade: "R$" },
  "RAIZ4.SA": { nome: "Raízen (RAIZ4)", unidade: "R$" },
  "PETR4.SA": { nome: "Petrobras (PETR4)", unidade: "R$" },
  "^BVSP": { nome: "Ibovespa", unidade: "pontos" },
  "BTC-USD": { nome: "Bitcoin (BTC-USD)", unidade: "US$" },
};

/** Nome do ativo; para códigos fora do mapa, o próprio código. */
export function nomeAtivo(ticker: string): string {
  return ATIVOS_ALERTA[ticker]?.nome ?? ticker;
}

/** Unidade do preço do ativo, ou "" se desconhecida. */
export function unidadeAtivo(ticker: string): string {
  return ATIVOS_ALERTA[ticker]?.unidade ?? "";
}
