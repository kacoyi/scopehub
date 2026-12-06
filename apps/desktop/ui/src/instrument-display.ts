import { priceTickFormat } from './chart-adapter/price-format';
import { formatNumber, getLocale, t } from './i18n';
import type { Instrument } from './market';

const sampleNames = new Map([
  ['SIM.CN.FUTURE.001', 'China futures'],
  ['SIM.CN.STOCK.001', 'China stock'],
  ['SIM.US.STOCK.001', 'US stock'],
]);

const assetName = (instrument: Instrument) => instrument.asset_class === 'future' ? 'Futures' : 'Stock';

export function instrumentName(instrument: Instrument) {
  const sampleName = sampleNames.get(instrument.id);
  return sampleName ? t(sampleName) : instrument.name;
}
export const symbol = (instrument: Instrument) => instrument.display_symbol.replace(/^SIM\./, '');
export const assetLabel = (instrument: Instrument) => t(assetName(instrument));

export function instrumentSearchTerms(instrument: Instrument) {
  const name = sampleNames.get(instrument.id);
  const asset = assetName(instrument);
  return [instrument.id, instrument.name, instrument.currency, asset, t(asset), ...(name ? [name, t(name)] : [])];
}

export function unitLabel(unit: string, appearance?: 'lowercase') {
  if (unit === 'contracts') return appearance === 'lowercase' ? t('contracts') : t('Contracts');
  if (unit === 'shares') return appearance === 'lowercase' ? t('shares') : t('Shares');
  return unit;
}

export function price(value: number, instrument: Instrument) {
  return formatNumber(value, priceTickFormat(instrument.price_tick));
}

function shortestDecimal(value: number) {
  const [mantissa = '0', power = '0'] = value.toExponential().split('e');
  const [whole, fraction = ''] = mantissa.split('.');
  return { coefficient: BigInt(whole + fraction), exponent: Number(power) - fraction.length };
}

// Mirror CSV admission in csv_bar_mapping._chart_decimal. A stored Bar has no decimal scale.
export function formatCsvBarValue(value: number, formatShortest: (value: number) => string = String) {
  const shortestText = formatShortest(value);
  if (!Number.isFinite(value) || Number.isSafeInteger(value)) return shortestText;
  if (!Number.isInteger(value)) {
    // Keep the shortest decimal only when its adjacent coefficients project elsewhere.
    const { coefficient, exponent } = shortestDecimal(value);
    if (Number(`${coefficient - 1n}e${exponent}`) !== value && Number(`${coefficient + 1n}e${exponent}`) !== value) {
      return shortestText;
    }
  }

  // Each doubling is exact. After k steps the decimal coefficient is integer * 5^k.
  // Even the smallest subnormal needs at most 1074 steps.
  let integer = Math.abs(value);
  let places = 0;
  while (!Number.isInteger(integer)) {
    integer *= 2;
    places++;
  }
  const digits = (BigInt(integer) * 5n ** BigInt(places)).toString();
  const sign = value < 0 ? '-' : '';
  if (shortestText.includes('e')) {
    const exponent = digits.length - places - 1;
    const fraction = digits.slice(1).replace(/0+$/, '');
    const mantissa = fraction ? `${digits[0]}.${fraction}` : digits[0];
    return `${sign}${mantissa}e${exponent >= 0 ? '+' : ''}${exponent}`;
  }
  if (places === 0) return sign + digits;
  const padded = digits.padStart(places + 1, '0');
  return `${sign}${padded.slice(0, -places)}.${padded.slice(-places)}`;
}

export function formatSourceBarValue(value: number) {
  return formatCsvBarValue(value, number => getLocale() === 'en' ? String(number)
    : formatNumber(number, { useGrouping: false, maximumSignificantDigits: 21 }));
}

export function priceChange(current: number, previous: number, instrument: Instrument) {
  if (instrument.price_tick != null) return price(Math.abs(current - previous), instrument);
  const end = shortestDecimal(current);
  const start = shortestDecimal(previous);
  const exponent = Math.min(end.exponent, start.exponent);
  const delta = end.coefficient * 10n ** BigInt(end.exponent - exponent)
    - start.coefficient * 10n ** BigInt(start.exponent - exponent);
  const amount = delta < 0n ? -delta : delta;
  return formatNumber(`${amount}e${exponent}`, { maximumSignificantDigits: 21 });
}
