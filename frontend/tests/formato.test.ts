/**
 * Testes da formatação de valores e instantes.
 *
 * Dinheiro chega como string decimal e **continua string** até virar texto na
 * tela. Converter para número no meio do caminho desfaria a precisão que o
 * backend inteiro mantém com Decimal e centavos inteiros — e o erro apareceria
 * num centavo perdido, que ninguém liga a esta função.
 */

import { describe, expect, it } from 'vitest'

import { formatarInstante, formatarReal, formatarValor } from '../src/formato'

describe('formatarReal', () => {
  it('põe o símbolo e a vírgula decimal do português', () => {
    expect(formatarReal('10.00')).toBe('R$ 10,00')
  })

  it('preserva os centavos exatamente como vieram', () => {
    expect(formatarReal('2074.80')).toBe('R$ 2.074,80')
    expect(formatarReal('0.07')).toBe('R$ 0,07')
  })

  it('não arredonda uma terceira casa para cima nem para baixo', () => {
    // O backend nunca manda três casas; se mandar, é sinal de defeito e o
    // valor tem de aparecer como veio em vez de ser silenciosamente ajustado.
    expect(formatarReal('1.005')).toContain('1,005')
  })

  it('mostra um traço quando não há valor', () => {
    expect(formatarReal(null)).toBe('—')
  })
})

describe('formatarValor', () => {
  it('mostra o valor com a moeda original ao lado', () => {
    expect(formatarValor('2.00', 'USD')).toBe('2.00 USD')
  })

  it('mostra um traço quando não há valor', () => {
    expect(formatarValor(null, 'USD')).toBe('—')
    expect(formatarValor('2.00', null)).toBe('2.00')
  })
})

describe('formatarInstante', () => {
  it('mostra um traço quando não há carimbo', () => {
    expect(formatarInstante(null)).toBe('—')
  })

  it('produz um texto com o ano do instante', () => {
    // Sem asserção de hora exata: o resultado depende do fuso da máquina, e
    // fixá-lo aqui tornaria o teste falso em outro computador.
    expect(formatarInstante('2026-08-17T16:41:03Z')).toContain('2026')
  })

  it('devolve o texto cru quando o carimbo não é uma data', () => {
    expect(formatarInstante('nada disso')).toBe('nada disso')
  })
})
