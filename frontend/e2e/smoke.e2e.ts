import { expect, test, type Page } from '@playwright/test'

const KEY = process.env.RECON_E2E_KEY ?? ''
const PAGES = ['/', '/exceptions', '/reviews', '/alerts', '/audit', '/files', '/runs']

async function signIn(page: Page) {
  await page.goto('/')
  await page.getByLabel('API key').fill(KEY)
  await page.getByLabel(/Keep the key for this tab/).check()
  await page.getByRole('button', { name: 'Open the desk' }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Overview' })).toBeVisible()
}

test.beforeAll(() => {
  if (!KEY) throw new Error('Set RECON_E2E_KEY to an ANALYST key of a seeded engine.')
})

test('an analyst works through the morning', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel('API key').fill('not-a-key')
  await page.getByRole('button', { name: 'Open the desk' }).click()
  await expect(page.getByRole('alert')).toBeVisible()
  await signIn(page)

  // The overview leads with what is due, and each figure leads to its exceptions.
  await expect(page.getByRole('heading', { level: 2, name: /exceptions? (is|are)/ })).toBeVisible()
  await page.getByRole('link', { name: /^All \d+ open$/ }).click()
  const table = page.getByRole('table', { name: 'Exceptions' })
  await expect(table).toBeVisible()

  // Take two exceptions at once.
  const boxes = table.locator('tbody').getByRole('checkbox')
  await boxes.nth(0).check()
  await boxes.nth(1).check()
  await page.getByRole('button', { name: 'Assign to me' }).click()
  await expect(page.getByText('2 exceptions assigned to')).toBeVisible()

  // Decide a proposed match with the keyboard alone.
  await page.getByRole('link', { name: /^Match review/ }).click()
  const pairs = page.locator('.review')
  await expect(pairs.first()).toBeVisible()
  const before = await pairs.count()
  await pairs.first().focus()
  await page.keyboard.press('y')
  await expect(page.getByText('Match confirmed')).toBeVisible()
  await expect(pairs).toHaveCount(before - 1)

  // Both actions are on record, and the record still verifies.
  await page.getByRole('link', { name: 'Audit trail' }).click()
  const trail = page.getByRole('table', { name: 'Audit entries' })
  await expect(trail.getByRole('cell', { name: 'Assign', exact: true }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Verify the trail' }).click()
  await expect(page.getByText('Every chain verified.')).toBeVisible()
})

test('every page fits a phone and logs no errors', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(String(error)))
  page.on('console', (message) => message.type() === 'error' && errors.push(message.text()))
  await page.setViewportSize({ width: 375, height: 812 })
  await signIn(page)
  for (const path of PAGES) {
    await page.goto(path)
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
    await expect(page.locator('[aria-busy="true"]')).toHaveCount(0)
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    )
    expect(overflow, `${path} scrolls sideways by ${overflow}px`).toBeLessThanOrEqual(0)
  }
  expect(errors).toEqual([])
})
