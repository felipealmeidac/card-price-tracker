/**
 * Formatação de valores e instantes para a tela.
 *
 * Dinheiro chega como string decimal e **continua string** aqui dentro. Passar
 * por `Number` desfaria, no último metro, a precisão que o backend mantém com
 * Decimal e centavos inteiros — e o prejuízo apareceria como um centavo que não
 * fecha, longe demais desta função para alguém ligar as duas coisas.
 */

const SEM_VALOR = '—'

/** Separa os milhares com ponto, como o português escreve. */
function agruparMilhares(inteiros: string): string {
  return inteiros.replace(/\B(?=(\d{3})+(?!\d))/g, '.')
}

/** `"2074.80"` vira `"R$ 2.074,80"`, sem passar por ponto flutuante. */
export function formatarReal(valor: string | null | undefined): string {
  if (valor === null || valor === undefined || valor === '') {
    return SEM_VALOR
  }

  const negativo = valor.startsWith('-')
  const absoluto = negativo ? valor.slice(1) : valor
  const [inteiros = '0', decimais] = absoluto.split('.')

  const corpo =
    decimais === undefined
      ? agruparMilhares(inteiros)
      : `${agruparMilhares(inteiros)},${decimais}`

  return `R$ ${negativo ? '-' : ''}${corpo}`
}

/** O valor original com sua moeda, para ficar ao lado do valor em real (R4.1). */
export function formatarValor(
  valor: string | null | undefined,
  moeda: string | null | undefined,
): string {
  if (valor === null || valor === undefined || valor === '') {
    return SEM_VALOR
  }
  return moeda ? `${valor} ${moeda}` : valor
}

/**
 * Instante em hora local.
 *
 * O carimbo chega com fuso explícito (`…Z`), então o navegador converte para a
 * hora de quem lê. Sem esse fuso a data seria interpretada como local e
 * apareceria adiantada — ver `app/api/tempo.py` no backend.
 */
export function formatarInstante(iso: string | null | undefined): string {
  if (iso === null || iso === undefined || iso === '') {
    return SEM_VALOR
  }

  const instante = new Date(iso)
  if (Number.isNaN(instante.getTime())) {
    // Devolve o texto cru: esconder um carimbo ilegível atrás de um traço
    // apagaria a pista de que a resposta veio malformada.
    return iso
  }

  return instante.toLocaleString('pt-BR', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}
