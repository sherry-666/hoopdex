import { describe, expect, it } from 'vitest';
import { formatBilingualLabel, t } from './i18n';

describe('i18n & bilingual tactical labels', () => {
  it('defaults to Chinese UI labels and switches cleanly to English', () => {
    expect(t('zh', 'tactical_board_2d')).toBe('二维动态战术板');
    expect(t('en', 'tactical_board_2d')).toBe('2D Animated Tactical Board');
  });

  it('formats tactical labels bilingually with Chinese and English', () => {
    expect(formatBilingualLabel('Horns')).toBe('牛角站位 (Horns)');
    expect(formatBilingualLabel('Spain Pick and Roll')).toBe('西班牙挡拆 (Spain Pick and Roll)');
    expect(formatBilingualLabel('Drop Coverage')).toBe('沉退防守 (Drop Coverage)');
    expect(formatBilingualLabel('Box-and-One')).toBe('一盯四联 (Box-and-One)');
    expect(formatBilingualLabel(null)).toBe('—');
  });
});
