/** Rótulo do último acesso: "Nunca", "Hoje", "Ontem" ou "há N dias". */
export function rotuloUltimoAcesso(iso: string | null, agora: Date = new Date()): string {
  if (!iso) return "Nunca";
  const dias = Math.floor((agora.getTime() - new Date(iso).getTime()) / 86_400_000);
  if (dias <= 0) return "Hoje";
  if (dias === 1) return "Ontem";
  return `há ${dias} dias`;
}
