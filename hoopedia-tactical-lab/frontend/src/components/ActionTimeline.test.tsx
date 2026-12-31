import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import type { ActionStep } from '../types';
import { ActionTimeline } from './ActionTimeline';

const step: ActionStep = {
  seq: 1, action: 'shot', label_zh: '投篮（区域未知 · 待确认）', actor: 'Unknown',
  actor_track_id: null, target: null, target_track_id: null, start_time: 2.4, end_time: 3.7,
  details: { shot_type: 'Shot', shot_zone: 'Unknown' }, evidence: 'Unassigned arc',
};

it('keeps a shot available for review when no shooter track survives', () => {
  const render = (actor: string, lang: 'zh' | 'en') => renderToStaticMarkup(
    <ActionTimeline time={2.5} lang={lang} steps={[{ ...step, actor }]} onJump={() => {}} />
  );
  const html = render('Unknown', 'zh');
  expect(html).toContain('出手人未知');
  expect(html).toContain('2.40s');
  expect(html).toContain('aria-current="time"');
  expect(render('Unknown', 'en')).toContain('Shooter unknown');
  expect(render('Blue 8', 'zh')).toContain('Blue 8');
});
