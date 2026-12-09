'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { createClient } from '@/lib/supabase/client'
import { erroNovaSenha, SENHA_MIN } from '@/lib/senha'
import { abrirSessao } from '@/lib/sessao-link'

const campo =
  'w-full rounded-md border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring'

export default function NovaSenhaPage() {
  const router = useRouter()
  const [estado, setEstado] = useState<'carregando' | 'pronto' | 'invalido'>('carregando')
  const [senha, setSenha] = useState('')
  const [confirmacao, setConfirmacao] = useState('')
  const [erro, setErro] = useState<string | null>(null)
  const [salvando, setSalvando] = useState(false)

  useEffect(() => {
    abrirSessao(createClient().auth, window.location.href, c => window.history.replaceState(null, '', c))
      .then(ok => setEstado(ok ? 'pronto' : 'invalido'))
      .catch(() => setEstado('invalido'))
  }, [])

  async function salvar(e: React.FormEvent) {
    e.preventDefault()
    const problema = erroNovaSenha(senha, confirmacao)
    setErro(problema)
    if (problema) return
    setSalvando(true)
    const { error } = await createClient().auth.updateUser({ password: senha })
    if (error) {
      setErro('Não foi possível salvar a senha. Tente outra senha ou peça um novo link.')
      setSalvando(false)
      return
    }
    router.push('/app/dashboard')
    router.refresh()
  }

  return (
    <div className="w-full max-w-sm space-y-6">
      <div className="text-center">
        <h1 className="text-2xl font-semibold tracking-tight">Nova senha</h1>
        <p className="mt-1 text-sm text-muted-foreground">Defina a senha da sua conta.</p>
      </div>

      {estado === 'carregando' && <p className="text-center text-sm text-muted-foreground">Verificando o link...</p>}

      {estado === 'invalido' && (
        <p role="alert" className="text-sm text-destructive">
          Link inválido ou expirado. Abra o link no mesmo navegador em que pediu a troca, ou peça um novo na tela de entrada.
        </p>
      )}

      {estado === 'pronto' && (
        <form onSubmit={salvar} className="space-y-4" noValidate>
          <div className="space-y-2">
            <label htmlFor="senha" className="text-sm font-medium">Nova senha</label>
            <input id="senha" type="password" autoComplete="new-password" required minLength={SENHA_MIN}
              value={senha} onChange={e => setSenha(e.target.value)} className={campo} />
          </div>
          <div className="space-y-2">
            <label htmlFor="confirmacao" className="text-sm font-medium">Repita a senha</label>
            <input id="confirmacao" type="password" autoComplete="new-password" required
              value={confirmacao} onChange={e => setConfirmacao(e.target.value)} className={campo} />
          </div>
          <p aria-live="polite" className="text-sm text-destructive">{erro}</p>
          <button type="submit" disabled={salvando}
            className="w-full rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50">
            {salvando ? 'Salvando...' : 'Salvar senha'}
          </button>
        </form>
      )}

      <p className="text-center text-sm">
        <Link href="/login" className="underline">Voltar para a entrada</Link>
      </p>
    </div>
  )
}
