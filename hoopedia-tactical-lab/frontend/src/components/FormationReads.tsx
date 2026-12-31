import { useMemo } from 'react';
import type { TrajectoryPoint, FormationAnalysis, FormationSummary, FormationWindow, Lang, TrackMeta } from '../types';
import { formatBilingualLabel } from '../i18n';

const reasons: Record<string, string[]> = {
  missing_players: ['同框人数不足', 'Too few players visible'],
  unknown_direction: ['进攻方向未知', 'Unknown attack direction'],
  short_tracks: ['连续同框或对位时间不足', 'Insufficient continuous tracks'],
  unstable_evidence: ['站位或跟防证据不足', 'Inconclusive spacing or movement'],
  weak_calibration: ['球场标定不足', 'Unreliable court calibration'],
  missing_tracks: ['缺少轨迹', 'No tracks'],
};
const roles: Record<string, string> = {
  'High post': '高位', Corner: '底角', Point: '弧顶', Wing: '侧翼', Perimeter: '外线',
  Interior: '内线', 'Low Post': '低位持球', 'Elbow Hub': '肘区策应', 'Off ball': '无球',
  Runner: '快下', Trailer: '跟进', Marker: '盯人', Chaser: '领防', Front: '前排', Back: '后排',
};
const evidence: Record<string, string[]> = {
  frames: ['首段帧数', 'Initial frames'], calibration: ['标定', 'Calibration'],
  moving_attackers: ['移动进攻人', 'Moving attackers'], stable_pairs: ['稳定对位', 'Stable pairs'],
  following: ['跟防', 'Following'], advancing: ['推进人数', 'Advancing'],
  handler_frames: ['持球帧', 'On-ball frames'], stable_players: ['站位稳定人数', 'Stable players'],
};

interface Props {
  analysis: FormationAnalysis;
  tracks: TrackMeta[];
  trajectories?: Record<string, Pick<TrajectoryPoint, 'timestamp' | 'observation_state' | 'reacquired'>[]>;
  lang: Lang;
  onJump: (time: number, ids: string[]) => void;
  onLoop: (window: FormationWindow) => void;
}

export function FormationReads({ analysis, tracks, trajectories, lang, onJump, onLoop }: Props) {
  const zh = lang === 'zh';
  const side = (s: string) => zh ? (s === 'offense' ? '进攻' : '防守') : s;
  const v = analysis.visibility;
  const recoveries = useMemo(() => tracks.flatMap(t =>
    (trajectories?.[t.track_id] ?? []).filter(p => p.reacquired && p.observation_state === 'observed')
      .map(p => ({ track: t, time: p.timestamp }))).sort((a, b) => a.time - b.time), [tracks, trajectories]);
  const byId = new Map(tracks.map(t => [t.track_id, t]));
  return <section className="space-y-2 rounded-lg border border-slate-700 bg-slate-900 p-3 text-xs text-slate-300">
    <h3 className="font-bold text-slate-100">{zh ? '阵型候选 · 实验版' : 'Formation candidates · Experimental'}</h3>
    {v && <p>
      {zh ? '双方各 5 人同框' : 'Full 5v5'} {v.full_frames} / {v.frames}
      {' · '}{zh ? '其中含二次匹配' : 'Including second-pass matches'} {v.reacquired_full_frames}
      {' · '}{zh ? '可检查防守的起点' : 'Eligible defensive starts'} {analysis.checks.defense}
    </p>}
    {recoveries.length > 0 && <details>
      <summary className="cursor-pointer text-cyan-200">
        {zh ? '二次匹配到的球员位置' : 'Reacquired detections'} · {recoveries.length}
      </summary>
      <p className="my-2 text-slate-400">{zh ? '点击查看原始检测框对应的位置。未计入纯插值补帧。'
        : 'Jump to a position supported by a detector box. Interpolations are excluded.'}</p>
      <div className="flex max-h-32 flex-wrap gap-2 overflow-auto">
        {recoveries.map(({ track, time }) => <button key={track.track_id + '/' + time}
          className="rounded border border-slate-700 px-2 py-1 hover:border-cyan-300"
          onClick={() => onJump(time, [track.track_id])}>T{track.track_num} · {time.toFixed(2)}s</button>)}
      </div>
    </details>}
    {Object.entries(analysis.reasons).map(([s, reason]) => <p key={s}>
      {side(s)} · {zh ? '未知' : 'Unknown'} · {reasons[reason]?.[zh ? 0 : 1] ?? reason}
    </p>)}
    {analysis.windows.length > 0 && <p className="text-slate-400">{zh
      ? '角色为推测，? 表示姓名未核实。坐标统一向右进攻，单位为英尺。分数表示规则证据强度。'
      : 'Inferred roles. ? marks unverified names. Coordinates in feet attacking right. Scores indicate rule strength.'}</p>}
    {analysis.windows.map(w => <article key={w.side+w.start_time} className="space-y-2 rounded bg-slate-950/60 p-3">
      <header className="flex flex-wrap items-center gap-3">
        <strong className={w.side === 'offense' ? 'text-cyan-200' : 'text-amber-200'}>
          {side(w.side)} · {zh ? formatBilingualLabel(w.label) : w.label}
        </strong>
        <span>{w.start_time.toFixed(2)}–{w.end_time.toFixed(2)}s · {w.duration.toFixed(2)}s</span>
        <span>{zh ? '强度' : 'Score'} {w.confidence.toFixed(2)}</span>
        <button className="text-cyan-300 underline" onClick={() => onLoop(w)}>{zh ? '循环回放' : 'Loop replay'}</button>
      </header>
      {w.evidence.occlusion === 1 && <p className="text-amber-200">
        {zh ? '包含短暂遮挡，已降低强度。快照取自完整帧。' : 'Brief occlusion. Reduced score and a fully observed snapshot.'}
      </p>}
      <p>{Object.entries(w.evidence).filter(([k]) => k !== 'occlusion').map(([k, n]) => (evidence[k]?.[zh ? 0 : 1] ?? k)+' '+n).join(' · ')}</p>
      <div className="flex flex-wrap gap-2">
        {w.players.map(p => {
          const t = byId.get(p.track_id);
          const name = t && (t.player_id || t.is_confirmed) ? t.display_name+(t.is_confirmed ? '' : ' ?') : 'T'+(t?.track_num ?? p.track_id);
          return <button key={p.track_id} onClick={() => onJump(w.snapshot, [p.track_id])}
            className="rounded border border-slate-700 px-2 py-1 text-left hover:border-cyan-300">
            {name} · {zh ? roles[p.role] ?? p.role : p.role}{p.on_ball && (zh ? ' · 持球' : ' · On ball')}
            <span className="block font-mono text-slate-400">{w.snapshot.toFixed(2)}s · ({p.x.toFixed(1)}, {p.y.toFixed(1)})</span>
          </button>;
        })}
      </div>
    </article>)}
  </section>;
}

export function TeamFormationSummary({ summary: s }: { summary: FormationSummary }) {
  return <section className="space-y-2 rounded-lg bg-slate-950/50 p-3 text-xs text-slate-300">
    <h3 className="font-bold">阵型候选 · 实验版</h3>
    {s.analyzed === 0 ? <p>暂无已分析的归队片段。请确认攻防球队后运行本地分析。</p> : <>
      <p>已分析 {s.analyzed} 段 · 全段未知 {s.unknown} 段 · 时间覆盖 {s.coverage == null ? '—' : (100*s.coverage).toFixed(2)+'%'}</p>
      {s.labels.map(row => <div key={row.label} className="flex flex-wrap justify-between gap-2">
        <span className="text-cyan-200">{formatBilingualLabel(row.label)}</span>
        <span>{row.possessions} 段 · {row.windows} 次 · {row.seconds.toFixed(2)}s</span>
      </div>)}
      <p>未识别 {s.unknown_seconds.toFixed(2)}s / {s.seconds.toFixed(2)}s · 仅限上传片段，不能推算全场使用率。</p>
    </>}
  </section>;
}
