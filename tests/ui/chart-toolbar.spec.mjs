import { expect, test } from '@playwright/test';
import { buildPreview, withWorkspace } from './ai-workflow-fixture.mjs';
import { painted } from './chart-pixels.mjs';
import { control } from './workspace-controls.mjs';
import { withTemporaryWorkspaceProfile } from './workspace-service.mjs';

const primaryActions = [
  'Search symbols', '1m', '5m', '1d', 'Candles', 'Close-price line', 'Settings', 'Ask AI',
  'Chart-only view',
];
const secondaryActions = ['Decision notes', 'Private records', 'Data sources', 'Language settings', 'Edit layout'];

async function expectUncoveredButton(button, name) {
  await expect(button).toHaveCount(1);
  await expect(button).toBeInViewport({ ratio: 1 });
  expect(await button.evaluate(element => {
    const { left, right, top, bottom } = element.getBoundingClientRect();
    return [[left + 4, top + 4], [right - 4, top + 4], [left + 4, bottom - 4], [right - 4, bottom - 4],
      [(left + right) / 2, (top + bottom) / 2]].every(([x, y]) => element.contains(document.elementFromPoint(x, y)));
  }), `${name} receives pointer input across the button`).toBe(true);
}

test.use({ locale: 'en-US' });
test.beforeAll(async ({}, testInfo) => {
  testInfo.setTimeout(900_000);
  await buildPreview();
});

for (const { width, height, chartWidth, chartHeight, usesOverflow = true, mobile = false } of [
  { width: 390, height: 844, mobile: true },
  { width: 800, height: 844, chartWidth: 493, chartHeight: 776 },
  { width: 1101, height: 844 },
  { width: 1180, height: 844 },
  { width: 1351, height: 900 },
  { width: 1366, height: 900, chartWidth: 987, chartHeight: 848, usesOverflow: false },
]) {
  test(`offline sample chart actions are visible and keyboard operable at ${width} × ${height}`, async ({ browser }, testInfo) => {
    await withTemporaryWorkspaceProfile(profile => withWorkspace(browser, profile, async page => {
      const pageErrors = [];
      const consoleErrors = [];
      page.on('pageerror', error => pageErrors.push(error.message));
      page.on('console', entry => { if (entry.type() === 'error') consoleErrors.push(entry.text()); });
      const toolbar = page.locator('.chart-topbar');
      const more = control(toolbar, 'More');
      const overflow = toolbar.getByRole('group', { name: 'More chart actions' });

      async function pressFromTab(button) {
        await expect(button).toBeEnabled();
        for (let step = 0; step < 50; step++) {
          if (await button.evaluate(element => element === document.activeElement)) break;
          await page.keyboard.press('Tab');
        }
        await expect(button).toBeFocused();
        await page.keyboard.press('Enter');
      }

      if (mobile) {
        await page.setViewportSize({ width: 360, height: 740 });
        await expect(toolbar.getByText('Default layout', { exact: true })).toBeVisible();
        await expectUncoveredButton(control(toolbar, 'Undo timeframe change'), 'Undo timeframe change');
        for (const name of [...primaryActions, 'More']) await expectUncoveredButton(control(toolbar, name), name);
        const settings = control(toolbar, 'Settings');
        const dialog = page.getByRole('dialog', { name: 'Settings', exact: true });
        await pressFromTab(settings);
        await expect(dialog).toBeVisible();
        await page.keyboard.press('Escape');
        await expect(dialog).toBeHidden();
        await expect(settings).toBeFocused();
        await page.screenshot({ path: testInfo.outputPath('empty-workspace-360.png') });
      }
      await page.setViewportSize({ width, height });
      await expect(toolbar.getByText('Default layout', { exact: true })).toBeVisible();
      await control(page, 'Open offline sample').click();
      const chart = page.getByRole('region', { name: 'Price chart' });
      const history = chart.locator('.history');
      await expect(history).toHaveAttribute('data-instrument', 'SIM.CN.FUTURE.001');
      await expect(history).toHaveAttribute('data-bars', '40');
      await expect.poll(() => painted(page)).toBeGreaterThan(0);
      await expect(toolbar.getByText('Default layout', { exact: true })).toBeVisible();

      const directActions = [...primaryActions, ...(usesOverflow ? ['More'] : secondaryActions)];
      const row = await toolbar.boundingBox();
      if (!mobile) expect(row.height).toBeLessThanOrEqual(52);
      for (const name of directActions) {
        const button = control(page, name);
        await expectUncoveredButton(button, name);
        if (!mobile) {
          const { y, height: buttonHeight } = await button.boundingBox();
          expect(Math.abs(y + buttonHeight / 2 - (row.y + row.height / 2))).toBeLessThan(2);
        }
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
      const searchButton = control(toolbar, 'Search symbols');
      const searchBounds = await searchButton.boundingBox();
      for (const icon of await searchButton.locator('svg').all()) {
        const { x, width: iconWidth } = await icon.boundingBox();
        expect(x).toBeGreaterThanOrEqual(searchBounds.x);
        expect(x + iconWidth).toBeLessThanOrEqual(searchBounds.x + searchBounds.width);
      }
      if (chartHeight) {
        const fullscreen = await control(toolbar, 'Chart-only view').boundingBox();
        expect(width - (fullscreen.x + fullscreen.width)).toBeLessThanOrEqual(10);
        const bounds = await chart.boundingBox();
        expect(bounds.width).toBeGreaterThanOrEqual(chartWidth);
        expect(bounds.height).toBeGreaterThanOrEqual(chartHeight);
      }
      await page.screenshot({ path: testInfo.outputPath('offline-sample.png') });

      async function activate(name) {
        if (usesOverflow && secondaryActions.includes(name)) {
          await pressFromTab(more);
          await expect(more).toHaveAttribute('aria-expanded', 'true');
          await pressFromTab(control(overflow, name));
          await expect(more).toHaveAttribute('aria-expanded', 'false');
        } else await pressFromTab(control(toolbar, name));
      }

      if (usesOverflow) {
        for (const name of secondaryActions) await expect(control(toolbar, name)).toHaveCount(0);
        await pressFromTab(more);
        for (const name of secondaryActions) {
          await expect(control(page, name)).toHaveCount(1);
          await expectUncoveredButton(control(overflow, name), name);
        }
        await page.screenshot({ path: testInfo.outputPath('overflow.png') });
        await page.keyboard.press('Tab');
        await expect(control(overflow, 'Decision notes')).toBeFocused();
        await page.keyboard.press('Escape');
        await expect(more).toHaveAttribute('aria-expanded', 'false');
        await expect(more).toBeFocused();
        await page.keyboard.press('Enter');
        await expect(more).toHaveAttribute('aria-expanded', 'true');
        await chart.getByRole('heading', { name: 'China futures', exact: true }).click();
        await expect(more).toHaveAttribute('aria-expanded', 'false');
      } else await expect(more).toHaveCount(0);

      await activate('Search symbols');
      const search = page.getByRole('dialog', { name: 'Search symbols' });
      await expect(search.getByRole('combobox')).toBeFocused();
      await page.keyboard.type('CN.STOCK.001');
      await expect(search.getByRole('option', { name: /CN\.STOCK\.001/, selected: true })).toBeVisible();
      await page.keyboard.press('Enter');
      await expect(search).toBeHidden();
      const symbol = 'SIM.CN.STOCK.001';
      await expect(history).toHaveAttribute('data-instrument', symbol);
      for (const timeframe of ['5m', '1m', '1d']) {
        await activate(timeframe);
        await expect(history).toHaveAttribute('data-timeframe', timeframe);
      }
      await activate('Close-price line');
      await expect(chart.getByRole('img', { name: `Close-price line and volume chart for ${symbol}` })).toBeVisible();
      await activate('Candles');
      await expect(chart.getByRole('img', { name: `Candlestick and volume chart for ${symbol}` })).toBeVisible();

      for (const [action, heading, close, loaded] of [
        ['Decision notes', 'Decision notes', 'Close decision notes', 'No saved decision notes.'],
        ['Private records', 'Private records', 'Close', 'No private records saved.'],
        ['Ask AI', 'AI conversation', 'Close panel'], ['Edit layout', 'Edit workspace layout', 'Close'],
        ['Language settings', 'Language settings', 'Close'], ['Settings', 'Settings', 'Close'],
      ]) {
        await activate(action);
        const dialog = page.getByRole(action === 'Ask AI' ? 'complementary' : 'dialog', { name: heading, exact: true });
        if (loaded) await expect(dialog.getByText(loaded, { exact: true })).toBeVisible();
        const closeButton = control(dialog, close);
        await expect(closeButton).toBeEnabled();
        if (action === 'Ask AI') {
          await expect(dialog.getByRole('textbox', { name: 'Question' })).toBeFocused();
          await pressFromTab(closeButton);
        } else if (action === 'Settings') await page.keyboard.press('Escape');
        else await closeButton.press('Enter');
        await expect(dialog).toBeHidden();
        if (action === 'Settings') await expect(control(page, 'Settings')).toBeFocused();
        if (usesOverflow && ['Edit layout', 'Language settings'].includes(action)) await expect(more).toBeFocused();
        await expect(history).toHaveAttribute('data-instrument', symbol);
        await expect(history).toHaveAttribute('data-timeframe', '1d');
      }
      await activate('Data sources');
      await expect(control(page, 'Leave sample')).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(control(page, 'Leave sample')).toBeHidden();
      await expect(usesOverflow ? more : control(page, 'Data sources')).toBeFocused();
      await activate('Chart-only view');
      const exit = control(page, 'Exit chart-only view');
      await expect(exit).toHaveAttribute('aria-pressed', 'true');
      await page.keyboard.press('Escape');
      await expect(control(page, 'Chart-only view')).toHaveAttribute('aria-pressed', 'false');
      await expect(history).toHaveAttribute('data-instrument', symbol);
      await expect(history).toHaveAttribute('data-timeframe', '1d');

      if (width === 800) {
        await activate('Edit layout');
        const editor = page.getByRole('dialog', { name: 'Edit workspace layout' });
        await editor.getByLabel('Layout name').fill('Narrow desk');
        await editor.getByLabel('Watchlist size (pixels)').fill('240');
        await control(editor, 'Preview layout').press('Enter');
        const apply = control(page, 'Apply layout');
        await expect(apply).toBeFocused();
        await page.keyboard.press('Enter');
        await expect(toolbar.getByText('Layout Narrow desk', { exact: true })).toBeVisible();
        const savedDock = page.locator('[data-layout-dock="right"]');
        await expect(savedDock).toHaveCSS('width', '240px');
      }
      if (consoleErrors.length) await testInfo.attach('preview console errors', { body: consoleErrors.join('\n'), contentType: 'text/plain' });
      expect(pageErrors).toEqual([]);
    }));
  });
}
