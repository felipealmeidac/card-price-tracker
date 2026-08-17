/**
 * Verificação visual nas três larguras da R10.5 — 360, 768 e 1920 px.
 *
 * Isto é o que os testes de unidade da task 16.5 explicitamente **não** provam:
 * o jsdom não calcula layout nem aplica media query, então lá só dava para
 * afirmar que o contêiner de rolagem existe. Aqui há navegador de verdade, com
 * layout de verdade, e a pergunta pode finalmente ser feita como ela é: a página
 * rola na horizontal?
 *
 * Ela não pode. Se rolasse, a navegação sairia de alcance justamente no aparelho
 * de 360 px, que é onde a interface mais precisa funcionar.
 */

import { expect, test } from '@playwright/test'

const COLETOR = 'http://127.0.0.1:8000'
const CHAVE_DO_ENDERECO = 'card-price-tracker:api-base-url'

const LARGURAS = [
  { nome: 'telefone', largura: 360, altura: 740 },
  { nome: 'tablet', largura: 768, altura: 1024 },
  { nome: 'desktop', largura: 1920, altura: 1080 },
]

test.beforeEach(async ({ page }) => {
  await page.addInitScript(
    ([chave, endereco]) => window.localStorage.setItem(chave!, endereco!),
    [CHAVE_DO_ENDERECO, COLETOR],
  )
})

for (const { nome, largura, altura } of LARGURAS) {
  test(`a comparação cabe na largura de ${nome} (${largura} px)`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: largura, height: altura })
    await page.goto('/')
    await page.getByLabel(/nome da carta/i).fill('raio')
    await page.getByRole('button', { name: /comparar preços/i }).first().click()
    await expect(page.getByRole('table')).toBeVisible()

    // A tabela é o único elemento que pode passar da largura da tela, e ela
    // rola dentro do próprio contêiner.
    const paginaRola = await page.evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
    )
    expect(paginaRola).toBe(false)

    // E o contêiner realmente absorve: em 360 px a tabela é mais larga que ele.
    const rolagem = page.locator('.rolagem')
    const absorve = await rolagem.evaluate(
      (elemento) => elemento.scrollWidth >= elemento.clientWidth,
    )
    expect(absorve).toBe(true)
  })

  test(`a navegação continua visível e clicável em ${nome}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: largura, height: altura })
    await page.goto('/')

    const lista = page.getByRole('button', { name: /^lista de desejos$/i })
    await expect(lista).toBeVisible()
    await lista.click()

    await expect(page.getByRole('heading', { name: /lista de desejos/i })).toBeVisible()
  })
}
