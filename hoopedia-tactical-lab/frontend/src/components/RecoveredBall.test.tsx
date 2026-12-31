import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import type { BallPoint, TrackMeta } from '../types';
import { RecoveredBallList, RecoveredBallMarker } from './RecoveredBall';

const point = { source: 'auto_crop', observation_state: 'observed', timestamp: 1.4,
  pixel_x: 965, pixel_y: 325, ball_handler_track_id: 'x' } as BallPoint;
const marker = { width: 1920, height: 1080, ball: [point], time: 1.4 };

it('places the marker in original coordinates only at the recovered sample', () => {
  const html = renderToStaticMarkup(<RecoveredBallMarker {...marker} />);
  expect(html).toContain('viewBox="0 0 1920 1080"');
  expect(html).toContain('cx="965"');
  expect(renderToStaticMarkup(<RecoveredBallMarker {...marker} time={1.5} />)).toBe('');
  expect(renderToStaticMarkup(<RecoveredBallMarker {...marker} ball={[{...point, source: 'manual'}]} />)).toBe('');
});

it('separates a recovered ball from a handler and excludes interpolations', () => {
  const html = renderToStaticMarkup(<RecoveredBallList lang="zh" onJump={() => {}}
    tracks={[{track_id: 'x', track_num: 8} as TrackMeta]} ball={[point, {...point, timestamp: 2, ball_handler_track_id: null},
      {...point, timestamp: 3, observation_state: 'interpolated'}]} />);
  expect(html).toContain('T8');
  expect(html).toContain('持球人未知');
  expect(html).not.toContain('3.00s');
});
