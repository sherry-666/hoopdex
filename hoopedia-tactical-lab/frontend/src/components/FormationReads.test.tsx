import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import type { TrackMeta, FormationAnalysis } from '../types';
import { FormationReads, TeamFormationSummary } from './FormationReads';

it('marks unconfirmed identity, measured time, location and the reason for missing defense', () => {
  const analysis: FormationAnalysis = {
    source: 'local_geometry_v1', duration: 3, checks: { offense: 1, defense: 0 },
    reasons: { defense: 'short_tracks' }, windows: [{
      side: 'offense', label: 'Horns', start_time: 1, end_time: 1.6, duration: .6, confidence: .6,
      evidence: { stable_players: 5 }, snapshot: 1.2,
      players: [{ track_id: 'x', role: 'Point', on_ball: true, x: 60, y: 24 }],
    }],
  };
  const tracks = [{ track_id: 'x', player_id: '1', display_name: 'Player A', is_confirmed: false }] as TrackMeta[];
  const html = renderToStaticMarkup(<FormationReads analysis={analysis} lang="zh" tracks={tracks} onLoop={()=>{}} onJump={()=>{}} />);
  for (const s of ['牛角', 'Player A ?', '弧顶', '1.20s', '60.0, 24.0', '循环回放', '防守 · 未知', '站位稳定人数 5']) expect(html).toContain(s);
});

it('distinguishes zero coverage from missing data', () => {
  const summary = { analyzed: 1, unknown: 1, coverage: 0, seconds: 5, unknown_seconds: 5, labels: [] };
  expect(renderToStaticMarkup(<TeamFormationSummary summary={summary} />)).toContain('0.00%');
  expect(renderToStaticMarkup(<TeamFormationSummary summary={{...summary, analyzed: 0, coverage: null}} />)).toContain('暂无');
});

it('separates real second-pass boxes from interpolated estimates', () => {
  const analysis: FormationAnalysis = {
    source: 'local_geometry_v1', duration: 3, checks: { offense: 2, defense: 1 },
    visibility: { frames: 10, full_frames: 3, reacquired_full_frames: 1, reacquired_positions: 1 },
    reasons: {}, windows: [],
  };
  const tracks = [{ track_id: 'a', track_num: 7 }] as TrackMeta[];
  const trajectories = { a: [
    { timestamp: .4, observation_state: 'observed' as const, reacquired: true },
    { timestamp: .6, observation_state: 'interpolated' as const, reacquired: true },
  ] };
  const html = renderToStaticMarkup(<FormationReads analysis={analysis} tracks={tracks} trajectories={trajectories}
    lang="zh" onJump={()=>{}} onLoop={()=>{}} />);
  expect(html).toContain('3 / 10');
  expect(html).toContain('T7 · 0.40s');
  expect(html).not.toContain('0.60s');
});
