// Volatilidade: a tela pede e mostra % ao ano; a API de saltos recebe fração ao dia.
// Mesma convenção de backend/simulation.py (anual ÷ √252).

export const PREGOES_POR_ANO = 252;

/** % ao ano (ex.: 25) → fração ao dia (ex.: 0,0157). */
export function anualParaDiaria(pctAno: number): number {
  return pctAno / 100 / Math.sqrt(PREGOES_POR_ANO);
}

/** Fração ao dia (ex.: 0,0157) → fração ao ano (ex.: 0,25). */
export function diariaParaAnual(fracaoDia: number): number {
  return fracaoDia * Math.sqrt(PREGOES_POR_ANO);
}
