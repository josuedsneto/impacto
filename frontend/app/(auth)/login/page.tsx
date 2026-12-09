'use client'

import { Suspense, useState } from 'react'
import Link from 'next/link'
import { useRouter, useSearchParams } from 'next/navigation'
import { createClient } from '@/lib/supabase/client'
import { destinoSeguro } from '@/lib/api'
import { emailValido } from '@/lib/senha'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

function LoginForm() {
  const router = useRouter()

  // Email + senha state
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  const [tab, setTab] = useState('senha')
  const [aviso, setAviso] = useState<string | null>(null)

  // Vindo de sessão expirada: mostra o aviso e guarda para onde voltar.
  const params = useSearchParams()
  const expirada = params.get('expirada') === '1'
  const voltar = destinoSeguro(params.get('voltar'))

  // Magic link state
  const [magicEmail, setMagicEmail] = useState('')
  const [magicError, setMagicError] = useState<string | null>(null)
  const [magicLoading, setMagicLoading] = useState(false)
  const [magicSent, setMagicSent] = useState(false)

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    setLoading(true)

    const supabase = createClient()
    const { error } = await supabase.auth.signInWithPassword({ email, password })

    if (error) {
      setError('Email ou senha inválidos.')
      setLoading(false)
      return
    }

    router.push(voltar)
    router.refresh()
  }

  // Mensagem neutra: não revela se o e-mail tem conta.
  async function handleEsqueci() {
    setError(null)
    setAviso(null)
    if (!emailValido(email)) {
      setError('Digite seu e-mail acima para receber o link.')
      return
    }
    const { error } = await createClient().auth.resetPasswordForEmail(email.trim(), {
      redirectTo: window.location.origin + '/nova-senha',
    })
    if (error) {
      setError('Não foi possível enviar o link. Tente novamente.')
      return
    }
    setAviso('Se o e-mail tiver acesso, você vai receber um link para criar uma nova senha.')
  }

  async function handleMagicLink(e: React.FormEvent) {
    e.preventDefault()
    setMagicError(null)
    setMagicLoading(true)

    const supabase = createClient()
    const { error } = await supabase.auth.signInWithOtp({
      email: magicEmail,
      options: {
        emailRedirectTo: window.location.origin + '/api/auth/callback',
      },
    })

    if (error) {
      setMagicError('Não foi possível enviar o link. Tente novamente.')
      setMagicLoading(false)
      return
    }

    setMagicSent(true)
    setMagicLoading(false)
  }

  return (
    <div className="w-full max-w-sm space-y-6">
      <div className="text-center">
        <h1 className="text-2xl font-semibold tracking-tight">Sugarcane</h1>
        <p className="mt-1 text-sm text-muted-foreground">Entre com sua conta</p>
      </div>

      {expirada && (
        <p role="status" className="rounded-md border border-input bg-muted px-3 py-2 text-sm">
          Sua sessão expirou. Entre novamente para continuar.
        </p>
      )}

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="w-full">
          <TabsTrigger value="senha" className="flex-1">Email + Senha</TabsTrigger>
          <TabsTrigger value="magic" className="flex-1">Link por e-mail</TabsTrigger>
        </TabsList>

        <TabsContent value="senha" className="mt-4">
          <form onSubmit={handleSubmit} className="space-y-4">
            <div className="space-y-2">
              <label htmlFor="email" className="text-sm font-medium">Email</label>
              <input
                id="email"
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={e => setEmail(e.target.value)}
                className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring"
              />
            </div>
            <div className="space-y-2">
              <label htmlFor="password" className="text-sm font-medium">Senha</label>
              <input
                id="password"
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={e => setPassword(e.target.value)}
                className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring"
              />
            </div>

            <p aria-live="polite" className="text-sm text-destructive">{error}</p>
            <p aria-live="polite" className="text-sm text-muted-foreground">{aviso}</p>

            <button
              type="submit"
              disabled={loading}
              className="w-full rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
            >
              {loading ? 'Entrando...' : 'Entrar'}
            </button>
            <button type="button" onClick={handleEsqueci} className="w-full text-sm underline">
              Esqueci a senha
            </button>
          </form>
        </TabsContent>

        <TabsContent value="magic" className="mt-4">
          {magicSent ? (
            <p className="text-sm text-center text-muted-foreground">
              Verifique seu email — enviamos um link de acesso.
            </p>
          ) : (
            <form onSubmit={handleMagicLink} className="space-y-4">
              <div className="space-y-2">
                <label htmlFor="magic-email" className="text-sm font-medium">Email</label>
                <input
                  id="magic-email"
                  type="email"
                  required
                  autoComplete="email"
                  value={magicEmail}
                  onChange={e => setMagicEmail(e.target.value)}
                  className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring"
                />
              </div>

              <p aria-live="polite" className="text-sm text-destructive">{magicError}</p>

              <button
                type="submit"
                disabled={magicLoading}
                className="w-full rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
              >
                {magicLoading ? 'Enviando...' : 'Enviar link de acesso'}
              </button>
            </form>
          )}
        </TabsContent>
      </Tabs>

      <p className="text-center text-sm text-muted-foreground">
        Não tem acesso? Peça ao administrador da sua usina.
      </p>
      <p className="text-center text-sm">
        <Link href="/" className="underline">Voltar para a página inicial</Link>
      </p>
    </div>
  )
}

export default function LoginPage() {
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  )
}
