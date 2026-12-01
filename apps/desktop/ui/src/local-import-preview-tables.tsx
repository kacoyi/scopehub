import { useState } from 'react';
import type { CsvPreview, PreviewIssue, PreviewRow } from '../../../../contracts/generated/protocol';
import { formatNumber, t } from './i18n';
import { formatCsvBarValue } from './instrument-display';
import { localCsvAuxiliaryRole, localCsvIssueMessage, renderLocalImportMessage, unmappedColumnReason } from './local-import-transport';
import { formatSourceBarTime } from './local-preview-chart';

function ungrouped(value: number) {
  return formatNumber(value, { useGrouping: false });
}

export function formatSourceLines(row: Pick<PreviewRow, 'line_start' | 'line_end'>) {
  return row.line_start === row.line_end ? ungrouped(row.line_start) : `${ungrouped(row.line_start)}–${ungrouped(row.line_end)}`;
}

function rawOnlyReason(reason: string) {
  const preserved = /^Preserved for review as (.+)\.$/.exec(reason);
  if (preserved?.[1]) return t('Preserved for review as {role}.', { role: localCsvAuxiliaryRole(preserved[1]) });
  if (reason === unmappedColumnReason || reason === 'Previous settlement price') return t(reason);
  return reason;
}

function IssueList({ issues }: { issues: PreviewIssue[] }) {
  return <ul className="local-import-issues">{issues.map((issue, index) =>
    <li key={`${issue.code}-${index}`}>{issue.field && <strong>{issue.field}{' · '}</strong>}
      {renderLocalImportMessage(localCsvIssueMessage(issue.message, issue.code))}
    </li>,
  )}</ul>;
}

function Diagnostics({ preview }: { preview: CsvPreview }) {
  const rejected = preview.rows.filter(row => row.issues.length);
  return <section className="local-import-card" aria-label={t('Diagnostics')}>
    <h2>{t('Diagnostics')}</h2>
    {preview.issues.length > 0 && <IssueList issues={preview.issues} />}
    {rejected.map(row => <div className="local-import-row-issues" key={row.record_number}>
      <h3>{t('Record {record} · Source lines {lines}', { record: ungrouped(row.record_number), lines: formatSourceLines(row) })}</h3>
      <IssueList issues={row.issues} />
    </div>)}
    {preview.issues.length === 0 && rejected.length === 0 && <p>{t('No issues in this preview.')}</p>}
    {preview.raw_only_columns.length > 0 && <details className="local-import-raw-only">
      <summary>{t('Columns kept in raw data ({count})', { count: ungrouped(preview.raw_only_columns.length) })}</summary>
      <ul>{preview.raw_only_columns.map(({ column, reason }, index) =>
        <li key={index}><strong>{column || t('Column {number}', { number: ungrouped(index + 1) })}</strong> · {rawOnlyReason(reason)}</li>)}</ul>
    </details>}
  </section>;
}

function RawValue({ value }: { value: string | undefined }) {
  if (value === undefined) return <span className="local-import-muted">—</span>;
  if (value === '') return <span className="local-import-muted">{t('Empty')}</span>;
  if (value.length > 240) return <details>
    <summary>{t('{count} characters', { count: formatNumber(value.length) })}</summary><pre>{value}</pre>
  </details>;
  return value;
}

function RawRows({ preview }: { preview: CsvPreview }) {
  const [page, setPage] = useState(0);
  const pageSize = 20;
  const first = page * pageSize;
  const pageRows = preview.rows.slice(first, first + pageSize);
  const width = Math.max(1, preview.header.length, ...preview.rows.map(row => row.raw_fields.length));
  const headers = Array.from({ length: width }, (_, index) => preview.header[index] || t('Column {number}', { number: ungrouped(index + 1) }));
  return <section className="local-import-card" aria-label={t('Raw CSV rows')}>
    <h2>{t('Raw CSV rows')}</h2>
    {preview.raw_header_text !== null && <div className="local-import-raw-header">
      <h3>{t('Raw header')}</h3><RawValue value={preview.raw_header_text} />
    </div>}
    {preview.rows.length === 0 ? <p>{t('No source records are available for this preview.')}</p> :
      <div className="local-import-table table-scroll" tabIndex={0} role="region" aria-label={t('Scroll raw CSV rows')}>
        <table aria-label={t('Raw CSV rows')}>
          <thead><tr><th scope="col">{t('Record')}</th><th scope="col">{t('Source lines')}</th>
            {headers.map((header, index) => <th scope="col" key={index}><RawValue value={header} /></th>)}
          </tr></thead>
          <tbody>{pageRows.map(row => <tr key={row.record_number}>
            <th scope="row">{ungrouped(row.record_number)}</th><td>{formatSourceLines(row)}</td>
            {row.raw_text === null ? headers.map((_, index) => <td key={index}><RawValue value={row.raw_fields[index]} /></td>)
              : <td colSpan={width}><RawValue value={row.raw_text} /></td>}
          </tr>)}</tbody>
        </table>
      </div>}
    {preview.rows.length > pageSize && <div className="local-import-table-nav">
      <p>{t('Records {first}–{last} of {total}', {
        first: ungrouped(first + 1), last: ungrouped(first + pageRows.length), total: ungrouped(preview.rows.length),
      })}</p>
      <button type="button" className="secondary-button" disabled={page === 0} onClick={() => setPage(page - 1)}>{t('Previous records')}</button>
      <button type="button" className="secondary-button" disabled={first + pageSize >= preview.rows.length} onClick={() => setPage(page + 1)}>{t('Next records')}</button>
    </div>}
  </section>;
}

export function NormalizedBars({ preview }: { preview: CsvPreview }) {
  const { series } = preview;
  return <section className="local-import-card" aria-label={t('Normalized bars')}>
    <h2>{t('Normalized bars')}</h2>
    {series && <p>{series.venue} · {series.timeframe} · {series.timezone} · {t('Volume in {unit}', { unit: series.quantity_unit })} · {series.price_adjustment}</p>}
    {preview.rows.some(row => row.normalized !== null) ?
      <div className="local-import-table table-scroll" tabIndex={0} role="region" aria-label={t('Scroll normalized bars')}>
        <table aria-label={t('Normalized bars')}>
          <thead><tr>{['Record', 'Source lines', 'Symbol', 'Start (UTC)', 'Trading day', 'Open', 'High', 'Low', 'Close', 'Volume'].map(label =>
            <th key={label} scope="col">{t(label, undefined, label === 'Close' ? 'price' : undefined)}</th>,
          )}</tr></thead>
          <tbody>{preview.rows.map(({ normalized: bar, ...row }) => bar && <tr key={row.record_number}>
            <th scope="row">{ungrouped(row.record_number)}</th><td>{formatSourceLines(row)}</td><td>{row.symbol}</td><td>{formatSourceBarTime(bar.time_ms)}</td>
            <td>{bar.trading_day}</td><td>{formatCsvBarValue(bar.open)}</td><td>{formatCsvBarValue(bar.high)}</td>
            <td>{formatCsvBarValue(bar.low)}</td><td>{formatCsvBarValue(bar.close)}</td>
            <td>{bar.volume === null ? t('Unknown') : formatCsvBarValue(bar.volume)}</td>
          </tr>)}</tbody>
        </table>
      </div> : <p>{t('No rows qualified as closed bars. Review the diagnostics and mapping.')}</p>}
  </section>;
}

export function CsvSourceReview({ preview }: { preview: CsvPreview }) {
  return <>
    <RawRows key={preview.mapping_revision} preview={preview} />
    <Diagnostics preview={preview} />
  </>;
}
