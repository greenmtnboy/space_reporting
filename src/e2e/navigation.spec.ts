import { test, expect } from '@playwright/test'

test('navigation to all main pages', async ({ page }) => {
    test.setTimeout(60000)

    // 1. Visit Home (Cosmic Explorer)
    await page.goto('./')
    await expect(page.getByTestId('cosmos-view')).toBeVisible()

    // 2. Navigate to Historic Timeline
    await page.getByTestId('nav-link-timeline').click()
    await expect(page).toHaveURL(/.*timeline/)
    await expect(page.getByTestId('timeline-view')).toBeVisible()

    // 3. Navigate to Rockets
    await page.getByTestId('nav-link-rockets').click()
    await expect(page).toHaveURL(/.*rockets/)
    await expect(page.getByTestId('rockets-view')).toBeVisible()

    // 4. Navigate to Satellites
    await page.getByTestId('nav-link-satellites').click()
    await expect(page).toHaveURL(/.*satellites/)
    await expect(page.getByTestId('satellites-view')).toBeVisible()

    // 5. Navigate to Engines
    await page.getByTestId('nav-link-engines').click()
    await expect(page).toHaveURL(/.*engines/)
    await expect(page.getByTestId('engines-view')).toBeVisible()

    // 6. Navigate to Info
    await page.getByTestId('nav-link-info').click()
    await expect(page).toHaveURL(/.*info/)
    await expect(page.getByTestId('info-view')).toBeVisible()

    // 7. Navigate back to Home (Cosmic Explorer)
    await page.getByTestId('nav-link-cosmos').click()
    await expect(page).toHaveURL(/.*space_reporting/)
    await expect(page.getByTestId('cosmos-view')).toBeVisible()
})

test('check page titles', async ({ page }) => {
    await page.goto('./')
    await expect(page).toHaveTitle(/Space Explorer/)
})
