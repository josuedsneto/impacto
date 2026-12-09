import { describe, expect, it } from 'vitest'
import { emailValido, erroNovaSenha } from './senha'

describe('senha.ts', () => {
  it('senha curta', () => {
    expect(erroNovaSenha('1234567', '1234567')).toMatch(/pelo menos 8/)
  })
  it('confirmação diferente', () => {
    expect(erroNovaSenha('12345678', '12345679')).toBe('As senhas não conferem.')
  })
  it('senha ok', () => {
    expect(erroNovaSenha('12345678', '12345678')).toBeNull()
  })
  it('e-mail', () => {
    expect(emailValido(' a@b.com ')).toBe(true)
    expect(emailValido('a@b')).toBe(false)
    expect(emailValido('sem-arroba')).toBe(false)
  })
})
