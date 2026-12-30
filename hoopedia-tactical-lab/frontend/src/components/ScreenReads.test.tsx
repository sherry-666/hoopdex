import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import type { ScreenRead } from '../types';
import { ScreenReads } from './ScreenReads';

const props = { lang: 'zh' as const, tracks: [], onJump: () => {} };
const pick: ScreenRead = {
  action: 'Ball Screen', handler: 'A1', screener: 'A2', on_ball_defender: 'D1',
  screen_defender: 'D2', coverage: null, reason: 'ambiguous_response',
  before_time: .1, contact_time: .8, end_time: 1, after_time: 2,
};

it('leaves legacy records alone and explains missing evidence on new runs', () => {
  expect(renderToStaticMarkup(<ScreenReads {...props} reads={[]} />)).toBe('');
  const diagnostics = { handler_frames: 0, frontcourt_frames: 0, proximity_frames: 0 };
  expect(renderToStaticMarkup(<ScreenReads {...props} reads={[]} diagnostics={diagnostics} />))
    .toContain('持球人位置不明确');
});

it('renders uncertain matchups and jumps inside confirmed coverage', () => {
  expect(renderToStaticMarkup(<ScreenReads {...props} reads={[pick]} />)).toContain('防守反应不够稳定');
  const read = { ...pick, contact_gap_s: .3, contact_samples: 5, coverage: 'Switch', reason: null, response_time: 1.2, duration: .4 };
  const html = renderToStaticMarkup(<ScreenReads {...props} reads={[read]} />);
  for (const value of ['实测 5 帧', '0.30 秒', '换防', 'A1', 'A2', 'D1', 'D2', '0.10s', '0.80s', '1.40s']) expect(html).toContain(value);
});

it('shows measured spacing without inventing coverage or a post-screen jump', () => {
  const read: ScreenRead = { ...pick, reason: 'short_window', matchup_samples: 4, matchup_start_time: .5,
    matchup_end_time: .9, rim_gap_ft: 6.2, post_samples: 0, post_span_s: 0 };
  const html = renderToStaticMarkup(<ScreenReads {...props} reads={[read]} />);
  for (const text of ['四人同框 4 帧', '距篮筐近 6.2 英尺', '防守待确认', '观察时间不足']) expect(html).toContain(text);
  expect(html).not.toContain('沉退');
  expect(html.match(/<button/g)).toHaveLength(2);
  const english = renderToStaticMarkup(<ScreenReads {...props} lang="en" reads={[{ ...read, rim_gap_ft: -2.1 }]} />);
  expect(english).toContain('2.1 ft farther from the rim');
});

it('keeps the receive jump on short handoff windows and hides only the after jump', () => {
  const html = renderToStaticMarkup(<ScreenReads {...props} reads={[{ ...pick, handoff_time: .65, post_samples: 0 }]} />);
  for (const text of ['手递手后掩护候选', 'A2 → A1', '接球', '0.65s', '掩护时']) expect(html).toContain(text);
  expect(html).not.toContain('2.00s');
});
