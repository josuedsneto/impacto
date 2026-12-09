// Validações de senha e e-mail para as telas de acesso. Retornam a mensagem de erro ou null.
export const SENHA_MIN = 8

export function erroNovaSenha(senha: string, confirmacao: string): string | null {
  if (senha.length < SENHA_MIN) return `A senha precisa ter pelo menos ${SENHA_MIN} caracteres.`
  if (senha !== confirmacao) return 'As senhas não conferem.'
  return null
}

export function emailValido(email: string): boolean {
  return /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.trim())
}
