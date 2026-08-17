/**
 * Endereço do coletor, resolvido em tempo de execução.
 *
 * A ordem é **guardado → variável de ambiente → padrão local**, e ela existe por
 * causa do Android: a variável é congelada no build, então um APK compilado com
 * `http://localhost:8000` aponta para o próprio telefone e nunca acha o coletor
 * (R10.2). O que o usuário grava no aparelho precisa vencer o que o build
 * decidiu, e precisa poder ser trocado depois (R11.2, R11.4).
 *
 * Nenhuma leitura de armazenamento derruba a aplicação: WebView com storage
 * desligado e navegação privada existem, e o custo de não ler é cair no padrão.
 */

export const CHAVE_DO_ENDERECO = 'card-price-tracker:api-base-url'
export const ENDERECO_PADRAO = 'http://localhost:8000'

/** Tira espaços e a barra final, que produziria `//api/...` na montagem. */
function normalizar(valor: string): string {
  return valor.trim().replace(/\/+$/, '')
}

function lerGuardado(): string | null {
  try {
    const bruto = localStorage.getItem(CHAVE_DO_ENDERECO)
    if (bruto === null) {
      return null
    }
    const limpo = normalizar(bruto)
    // Um valor em branco é ausência, não configuração: tratá-lo como endereço
    // faria toda requisição sair para uma URL relativa vazia.
    return limpo === '' ? null : limpo
  } catch {
    return null
  }
}

/** O endereço em uso agora. */
export function enderecoDaApi(): string {
  const guardado = lerGuardado()
  if (guardado !== null) {
    return guardado
  }

  const doAmbiente = normalizar(import.meta.env.VITE_API_BASE_URL ?? '')
  return doAmbiente === '' ? ENDERECO_PADRAO : doAmbiente
}

/** Se o usuário já escolheu um endereço — o gatilho do primeiro uso (R11.2). */
export function enderecoFoiConfigurado(): boolean {
  return lerGuardado() !== null
}

/** Grava o endereço escolhido. Silencioso se o armazenamento recusar. */
export function definirEnderecoDaApi(url: string): void {
  try {
    localStorage.setItem(CHAVE_DO_ENDERECO, normalizar(url))
  } catch {
    // Sem armazenamento o endereço vale só para esta sessão — ainda melhor que
    // impedir o usuário de apontar para o coletor.
  }
}

/** Descarta o endereço guardado e volta à ordem de resolução. */
export function esquecerEnderecoDaApi(): void {
  try {
    localStorage.removeItem(CHAVE_DO_ENDERECO)
  } catch {
    // Ver acima.
  }
}
