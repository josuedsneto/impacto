import { describe, expect, it } from 'vitest'
import { abrirSessao, type AuthLink } from './sessao-link'

// Simula o supabase-js: getUser só acha o usuário se a URL ainda tem o ?code= (troca PKCE).
function fake(urlAtual: { href: string }, chamadas: string[] = []): AuthLink {
  return {
    async verifyOtp(p) { chamadas.push(`otp:${p.type}`) },
    async setSession() { chamadas.push('setSession') },
    async getUser() {
      const temSessao = new URL(urlAtual.href).searchParams.has('code') || chamadas.length > 0
      return { data: { user: temSessao ? { id: 'u' } : null } }
    },
  }
}

describe('abrirSessao', () => {
  it('?code= PKCE: limpa a URL só depois da troca', async () => {
    const atual = { href: 'https://s.test/nova-senha?code=abc' }
    const ok = await abrirSessao(fake(atual), atual.href, c => { atual.href = 'https://s.test' + c })
    expect(ok).toBe(true)
    expect(atual.href).toBe('https://s.test/nova-senha')
  })
  it('?token_hash= usa verifyOtp', async () => {
    const chamadas: string[] = []
    const atual = { href: 'https://s.test/nova-senha?token_hash=t&type=recovery' }
    expect(await abrirSessao(fake(atual, chamadas), atual.href, () => {})).toBe(true)
    expect(chamadas).toEqual(['otp:recovery'])
  })
  it('#access_token usa setSession', async () => {
    const chamadas: string[] = []
    const atual = { href: 'https://s.test/nova-senha#access_token=a&refresh_token=r' }
    expect(await abrirSessao(fake(atual, chamadas), atual.href, () => {})).toBe(true)
    expect(chamadas).toEqual(['setSession'])
  })
  it('sem link: inválido, não mexe na URL', async () => {
    let limpou = false
    const atual = { href: 'https://s.test/nova-senha' }
    expect(await abrirSessao(fake(atual), atual.href, () => { limpou = true })).toBe(false)
    expect(limpou).toBe(false)
  })
})
