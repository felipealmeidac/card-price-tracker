/**
 * O caminho que o usuário realmente percorre: buscar, comparar, acompanhar,
 * ver histórico.
 *
 * A asserção mais importante do arquivo é a da comparação: **toda loja aparece
 * com um status**. É a regressão mais provável e a mais silenciosa — filtrar a
 * loja sem preço não quebra nada, não gera erro, e faz o usuário concluir que a
 * carta não é vendida ali. Um teste unitário com carga simulada garante isso
 * contra um dublê; só o E2E garante contra o banco e o serviço de verdade.
 */

import { expect, test } from '@playwright/test'

const COLETOR = 'http://127.0.0.1:8000'
const CHAVE_DO_ENDERECO = 'card-price-tracker:api-base-url'

// Os quatro mercados que o banco liga a Magic.
const MERCADOS_DE_MAGIC = ['tcgplayer', 'cardmarket', 'mypcards', 'ligamagic']

test.beforeEach(async ({ page }) => {
  // Grava o endereço antes de qualquer script da página rodar. Além de apontar
  // para a porta certa, isto exercita o caminho de configuração em tempo de
  // execução — o mesmo que o APK vai usar (R10.2, R11.2).
  await page.addInitScript(
    ([chave, endereco]) => window.localStorage.setItem(chave!, endereco!),
    [CHAVE_DO_ENDERECO, COLETOR],
  )
})

test('busca encontra a carta semeada', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel(/nome da carta/i).fill('raio')

  await expect(page.getByText('Lightning Bolt')).toBeVisible()
  await expect(page.getByRole('listitem').first()).toContainText('M10')
})

test('busca com dois caracteres não consulta o coletor', async ({ page }) => {
  const pedidos: string[] = []
  page.on('request', (pedido) => {
    if (pedido.url().includes('/api/search')) {
      pedidos.push(pedido.url())
    }
  })

  await page.goto('/')
  await page.getByLabel(/nome da carta/i).fill('ra')
  await expect(page.getByText(/pelo menos 3 caracteres/i)).toBeVisible()

  expect(pedidos).toEqual([])
})

test('a comparação mostra TODA loja, cada uma com um status', async ({
  page,
}) => {
  await page.goto('/')
  await page.getByLabel(/nome da carta/i).fill('raio')
  await page.getByRole('button', { name: /comparar preços/i }).first().click()

  const tabela = page.getByRole('table')
  await expect(tabela).toBeVisible()

  // Nenhuma some — nem a que não tem integração, nem a que só o coletor visita.
  const linhas = tabela.locator('tbody tr')
  await expect(linhas).toHaveCount(MERCADOS_DE_MAGIC.length)

  for (const mercado of MERCADOS_DE_MAGIC) {
    const linha = linhas.filter({ hasText: mercado })
    await expect(linha).toHaveCount(1)
    // A célula de situação nunca fica vazia: sem preço é uma afirmação, não
    // uma ausência.
    await expect(linha.locator('td').nth(1)).not.toBeEmpty()
  }
})

test('a loja só-de-coleta aparece com status, não sumida', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel(/nome da carta/i).fill('raio')
  await page.getByRole('button', { name: /comparar preços/i }).first().click()

  const liga = page.getByRole('table').locator('tbody tr').filter({
    hasText: 'ligamagic',
  })

  await expect(liga).toHaveCount(1)
  await expect(liga).toContainText(/loja não integrada|ainda não coletado|coletando/i)
})

test('o provedor intermediário é nomeado ao lado do mercado', async ({
  page,
}) => {
  await page.goto('/')
  await page.getByLabel(/nome da carta/i).fill('raio')
  await page.getByRole('button', { name: /comparar preços/i }).first().click()

  // R5.17: o preço do TCGplayer chega pelo Scryfall, e a tela precisa dizer.
  const tcg = page.getByRole('table').locator('tbody tr').filter({
    hasText: 'tcgplayer',
  })
  await expect(tcg).toContainText(/via scryfall/i)
})

test('acompanhar a carta persiste depois de recarregar', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel(/nome da carta/i).fill('raio')
  await page.getByRole('button', { name: /comparar preços/i }).first().click()
  await expect(page.getByRole('table')).toBeVisible()

  await page.getByRole('button', { name: /acompanhar esta carta/i }).click()
  await expect(page.getByText(/passou a ser acompanhada|já era acompanhada/i)).toBeVisible()

  await page.reload()
  await page.getByRole('button', { name: /^lista de desejos$/i }).click()

  // A entrada sobrevive ao recarregamento porque vive no banco, e não na aba.
  await expect(page.getByRole('listitem').filter({ hasText: 'Lightning Bolt' })).toHaveCount(1)
})

test('o histórico de uma carta nova explica a falta de dados', async ({
  page,
}) => {
  await page.goto('/')
  await page.getByRole('button', { name: /^lista de desejos$/i }).click()
  await page.getByRole('button', { name: /^histórico$/i }).first().click()

  // R8.3: um gráfico vazio se leria como "o preço não mudou".
  await expect(
    page.getByText(/ainda não há histórico suficiente/i),
  ).toBeVisible()
  await expect(page.getByLabel(/período/i)).toHaveValue('90')
})

test('uma falha do coletor mostra o motivo e oferece tentar de novo', async ({
  page,
}) => {
  await page.route('**/api/search*', (rota) => rota.abort('connectionrefused'))

  await page.goto('/')
  await page.getByLabel(/nome da carta/i).fill('raio')

  // R10.4 e R11.3: o endereço configurado aparece junto do erro, senão não há
  // como distinguir endereço errado de coletor fora do ar.
  const alerta = page.getByRole('alert')
  await expect(alerta).toContainText(COLETOR)
  await expect(alerta.getByRole('button', { name: /tentar de novo/i })).toBeVisible()
})
