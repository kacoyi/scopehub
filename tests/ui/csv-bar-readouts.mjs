import { test, expect } from '@playwright/test';
import { createHash, randomUUID } from 'node:crypto';
import { mkdir, mkdtemp, realpath, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { requiredLocalImportBridge, startLocalImportBridge } from './local-import-bridge.mjs';
import { control, openPanel } from './workspace-controls.mjs';

export function testCsvBarReadouts(equity, locale) {
  test(`Published CSV legend and shared inspection display the admitted bar (${locale})`, {
    tag: ['@profile-local-csv', '@real-local-import-bridge'],
  }, async ({ page }) => {
    const label = (english, chinese) => locale === 'en' ? english : chinese;
    const close = '1234567890123456.25';
    const volume = '1000000000000000128';
    const root = await mkdtemp(join(await realpath(tmpdir()), 'scopehub-csv-readouts-'));
    const folder = join(root, 'source');
    let bridge;
    try {
      const csv = [equity.header,
        ['000731', '2026-04-14', '10.10', '10.25', '10.05', '10.10', ''],
        ['000731', '2026-04-15', '1234567890123456', '1234567890123456.5', '0.1', close, volume],
      ].map(row => row.join(',') + '\n').join('');
      await mkdir(folder, { mode: 0o700 });
      await writeFile(join(folder, 'readouts.csv'), csv);
      bridge = startLocalImportBridge(requiredLocalImportBridge(), join(root, 'profile'), folder, { workspace: true });
      const market = async (operation, payload) => {
        const reply = await bridge.request('execute_operation', {
          operation: `market.${operation}`, requestId: randomUUID(), payload: { version: 1, ...payload },
        });
        expect(reply.error).toBeUndefined();
        return reply.result;
      };
      const { result: catalog } = await bridge.request('choose_local_csv_folder', {});
      const source = { folder_id: catalog.folder_id, file_id: catalog.files[0].file_id, expected_sha256: createHash('sha256').update(csv).digest('hex') };
      const mapping = {
        version: 1, revision: 'chart-readouts', encoding: 'utf-8', delimiter: ',', record_kind: 'native_ohlcv',
        timestamp_convention: 'bar_start', volume_semantics: 'per_bar', ...equity.settings, columns: equity.columns,
      };
      const review = { ...source, mapping, row_limit: 2 };
      const { preview } = await market('previewLocalImport', review);
      expect(preview.rows.map(row => row.normalized?.trading_day)).toEqual(['2026-04-14', '2026-04-15']);
      const { record } = await market('saveLocalImportMapping', review);
      const { revision } = await market('publishLocalImport', { ...source, review_revision: record.review_revision });
      await page.exposeBinding('testNativeInvoke', (_, command, args) => bridge.request(command, args));
      await page.addInitScript(language => {
        localStorage.setItem('scopehub.ui.language.v1', language);
        window.isTauri = true;
        window.__SCOPEHUB_DESKTOP_WORKSPACE__ = true;
        window.__TAURI_INTERNALS__ = { async invoke(command, args) {
          const reply = await window.testNativeInvoke(command, args);
          if (reply.error) throw reply.error;
          return reply.result;
        } };
      }, locale);
      await page.goto('/');
      const open = label('Open published CSV', '打开已发布的 CSV');
      await control(page, open).click();
      const dialog = page.getByRole('dialog', { name: open });
      await dialog.getByLabel(label('Revision ID', '修订版本 ID')).fill(revision.revision_id);
      await control(dialog, label('Open frozen chart', '打开冻结图表')).click();
      const sourceRows = dialog.getByRole('region', { name: label('Published source provenance', '已发布版本的数据来源') });
      await expect(sourceRows).toContainText(revision.revision_id);
      await sourceRows.getByText(label('Source rows (2)', '源数据行（2）'), { exact: true }).click();
      const table = sourceRows.getByRole('table', { name: label('Published source rows', '已发布版本的源数据行') });
      await expect(table.locator('tbody tr td:nth-child(5)')).toHaveText(['10.1', close]);

      const selectedBar = label('Selected bar', '所选 K 线');
      const financialValues = ['1234567890123456', '1234567890123456.5', '0.1', close, volume];
      const legend = dialog.getByLabel(selectedBar, { exact: true });
      await expect(legend.locator('b')).toHaveText([...financialValues, '2026-04-15']);

      const evidence = dialog.getByRole('region', { name: label('Shared chart evidence', '共享图表证据') });
      const barToShare = evidence.getByLabel(label('Bar to share', '要共享的 K 线'));
      const share = control(evidence, label('Share selected bar', '共享所选 K 线'));
      const inspect = control(evidence, label('Inspect shared bar', '查看共享 K 线'));
      await expect(inspect).toBeDisabled();
      for (const [index, expectedClose] of ['10.1', close].entries()) {
        await barToShare.selectOption(String(Date.parse(equity.times[index])));
        await share.click();
        const time = `2026-04-${14 + index} 01:30:00 UTC`;
        await expect(evidence.getByText(`${label('Shared bar', '共享 K 线')} · ${time}`, { exact: true })).toBeVisible();
        await inspect.click();
        await expect(evidence.getByText(`${time} · ${label('Close', '收盘价')} ${expectedClose}`, { exact: true })).toBeVisible();
      }
      await control(evidence, label('Clear shared selection', '清除共享选区')).click();
      await expect(inspect).toBeDisabled();
      await expect(evidence.getByText(`${label('Close', '收盘价')} ${close}`)).toHaveCount(0);

      await control(dialog, label('Use as workspace source', '用作工作台数据源')).click();
      await expect(dialog).toBeHidden();
      const workspaceLegend = page.getByLabel(selectedBar, { exact: true });
      await expect(workspaceLegend.locator('b')).toHaveText([...financialValues, '2026-04-15']);
      await openPanel(page, label('Data window', '数据窗口'));
      const dataWindow = page.getByRole('complementary', { name: label('Data window', '数据窗口') });
      const bars = dataWindow.getByRole('table', { name: label('Historical bars', '历史 K 线') });
      const time = '2026-04-14T01:30:00.000Z';
      const lastTime = '2026-04-15T01:30:00.000Z';
      const ordinaryValues = ['10.1', '10.25', '10.05', '10.1', label('Unknown', '未知')];
      const financialCells = timestamp => bars.getByRole('row').filter({ hasText: timestamp })
        .locator('td:nth-child(n+3):nth-child(-n+7)');
      await expect(financialCells(lastTime)).toHaveText(financialValues);
      await expect(financialCells(time)).toHaveText(ordinaryValues);
      await control(dataWindow, label(`Select bar at ${time}`, `选择 ${time} 的 K 线`)).click();
      await expect(workspaceLegend.locator('b')).toHaveText([...ordinaryValues, '2026-04-14']);

      await openPanel(page, label('Watchlist', '自选列表'));
      const details = page.getByRole('region', { name: label('Selected instrument details', '所选品种详情') });
      await expect(details.locator('.quote')).toHaveText(close);
      await expect(details.locator('.range-values span')).toHaveText([financialValues[2], financialValues[1]]);
      await expect(details.getByText(`${volume} ${label('shares', '股')}`, { exact: true })).toBeVisible();
    } finally {
      await bridge?.close();
      await rm(root, { recursive: true, force: true });
    }
  });
}
