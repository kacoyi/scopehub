import { expect } from '@playwright/test';

export function control(page, name) {
  return page.getByRole('button', { name, exact: true });
}

export async function expectWorkspacePrimaryFocus(button, theme) {
  await expect(button).toBeFocused();
  await expect(button).toHaveCSS('color-scheme', theme);
  const style = await button.evaluate(element => {
    const { color, backgroundColor, outlineColor } = getComputedStyle(element);
    return { color, fill: backgroundColor, ring: outlineColor,
      surface: getComputedStyle(element.closest('dialog')).backgroundColor };
  });
  const luminance = rgb => rgb.match(/\d+/g).map(value => Number(value) / 255)
    .map(s => s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4)
    .reduce((sum, s, i) => sum + s * [0.2126, 0.7152, 0.0722][i], 0);
  const contrast = (first, second) => {
    const [dark, light] = [luminance(first), luminance(second)].sort((a, b) => a - b);
    return (light + 0.05) / (dark + 0.05);
  };
  await expect(button).toHaveCSS('outline-style', 'solid');
  await expect(button).toHaveCSS('outline-width', '2px');
  await expect(button).toHaveCSS('outline-offset', '2px');
  expect(contrast(style.ring, style.surface)).toBeGreaterThanOrEqual(3);
  expect(contrast(style.color, style.fill)).toBeGreaterThanOrEqual(4.5);
}

export function watchlistSymbol(page, id) {
  const symbol = id.replace(/^SIM\./, '').replaceAll('.', '\\.');
  return page.getByRole('button', { name: new RegExp(symbol) });
}

export async function openPanel(page, name) {
  const toggle = control(page, name);
  if (await toggle.getAttribute('aria-expanded') !== 'true') await toggle.click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
}

export async function leaveSample(page) {
  await openPanel(page, 'Data sources');
  await control(page, 'Leave sample').click();
  await expect(control(page, 'Open offline sample')).toBeVisible();
  await expect(page.locator('.chart canvas')).toHaveCount(0);
}
