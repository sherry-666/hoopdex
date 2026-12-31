import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import type { LocalMatchup, TrackMeta } from '../types';
import { LocalMatchups } from './LocalMatchups';

const props = { lang: 'zh' as const, onLoop: () => {}, onJump: () => {},
  tracks: [{ track_id: 'h', track_num: 4, is_confirmed: false, display_name: 'Guess' } as TrackMeta] };
const read: LocalMatchup = {
  kind: 'screen_path', handler: 'h', screener: 's', defenders: ['a'], start: 1, end: 1.4, focus: 1.2,
  samples: 3, controls: 2, distance_ft: 3, coverage: null, response_time: null,
};
it('omits old records and keeps uncertain names and coverage out of the verdict', () => {
  expect(renderToStaticMarkup(<LocalMatchups {...props} reads={[]} />)).toBe('');
  const html = renderToStaticMarkup(<LocalMatchups {...props} reads={[read]} />);
  for (const text of ['疑似持球掩护', '防守应对未知', '2/3', '循环复看', 'T4']) expect(html).toContain(text);
  expect(html).not.toContain('Guess');
});
it('distinguishes proximity from a timed response', () => {
  const html = renderToStaticMarkup(<LocalMatchups {...props} lang="en" reads={[
    {...read, kind: 'two_close', screener: null, defenders: ['a','b']},
    {...read, coverage: 'Switch', response_time: 1.7, end: 2},
  ]} />);
  expect(html).toContain('Trap unconfirmed');
  expect(html).toContain('Switch 1.70s');
});
