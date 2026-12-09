import type { EmailOtpType } from '@supabase/supabase-js'

// Só o que usamos do cliente Supabase (facilita o teste).
export interface AuthLink {
  verifyOtp(p: { token_hash: string; type: EmailOtpType }): Promise<unknown>
  setSession(p: { access_token: string; refresh_token: string }): Promise<unknown>
  getUser(): Promise<{ data: { user: unknown } }>
}

// Abre a sessão de recuperação (ou de convite) vinda do link do e-mail.
// Aceita os três formatos do Supabase: ?code= (PKCE), ?token_hash= e #access_token=.
// A URL só é limpa DEPOIS de getUser: o ?code= é trocado pelo próprio cliente ao iniciar,
// e getUser espera essa troca. Limpar antes faz o código se perder.
export async function abrirSessao(auth: AuthLink, href: string, limparUrl: (caminho: string) => void): Promise<boolean> {
  const url = new URL(href)
  const tokenHash = url.searchParams.get('token_hash')
  const tipo = url.searchParams.get('type')
  const hash = new URLSearchParams(url.hash.slice(1))
  const access = hash.get('access_token')
  const refresh = hash.get('refresh_token')
  try {
    if (tokenHash && (tipo === 'recovery' || tipo === 'invite')) {
      await auth.verifyOtp({ token_hash: tokenHash, type: tipo })
    } else if (access && refresh) {
      await auth.setSession({ access_token: access, refresh_token: refresh })
    }
    const { data } = await auth.getUser()
    return !!data.user
  } finally {
    if (tokenHash || access || url.searchParams.has('code')) limparUrl(url.pathname)
  }
}
