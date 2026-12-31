import type { BallPoint, Lang, TrackMeta } from '../types';

function measured(b: BallPoint) {
  return b.source === 'auto_crop' && b.observation_state === 'observed'
    && b.pixel_x != null && b.pixel_y != null;
}

interface MarkerProps {
  ball: BallPoint[];
  time: number;
  width?: number | null;
  height?: number | null;
}

export function RecoveredBallMarker({ ball, time, width, height }: MarkerProps) {
  if (!width || !height) return null;
  const hit = ball.find(b => measured(b) && Math.abs(b.timestamp - time) < .025);
  if (!hit) return null;
  return <svg className="pointer-events-none absolute inset-0 h-full w-full" aria-hidden="true"
    viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="xMidYMid meet">
    <circle cx={hit.pixel_x!} cy={hit.pixel_y!} r={height * .032} fill="none"
      stroke="#67e8f9" strokeWidth={height * .005} />
  </svg>;
}

interface ListProps {
  ball: BallPoint[];
  tracks: TrackMeta[];
  lang: Lang;
  onJump: (time: number, ids: string[]) => void;
}

export function RecoveredBallList({ ball, tracks, lang, onJump }: ListProps) {
  const hits = ball.filter(measured);
  if (!hits.length) return null;
  const zh = lang === 'zh';
  return <details className="rounded-lg border border-slate-700 bg-slate-900 p-3 text-xs text-slate-300">
    <summary className="cursor-pointer font-semibold text-cyan-200">
      {zh ? '放大复检找到的篮球' : 'Ball detections from zoomed views'} · {hits.length}
    </summary>
    <p className="my-2 text-slate-400">{zh ? '点击时间查看原片中的青色圆圈。T 为轨迹编号。'
      : 'Jump to the cyan circle on the video. T identifies a track.'}</p>
    <div className="flex max-h-32 flex-wrap gap-2 overflow-auto">
      {hits.map(b => {
        const track = tracks.find(t => t.track_id === b.ball_handler_track_id);
        return <button key={b.timestamp} className="rounded border border-slate-700 px-2 py-1 hover:border-cyan-300"
          onClick={() => onJump(b.timestamp, track ? [track.track_id] : [])}>
          {b.timestamp.toFixed(2)}s · {track ? 'T' + track.track_num : zh ? '持球人未知' : 'Unknown handler'}
        </button>;
      })}
    </div>
  </details>;
}
