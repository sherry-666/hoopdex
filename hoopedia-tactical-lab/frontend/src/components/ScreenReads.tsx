import type { Lang, ScreenDiagnostics, ScreenRead, TrackMeta } from '../types';
import { formatBilingualLabel } from '../i18n';

const reasons = {
  unclear_before: ['掩护前的对位不明确', 'Unclear initial matchups'],
  unclear_contact: ['未看清领防人经过掩护', 'Screen contact unclear'],
  short_window: ['持球动作结束或球权不明，观察时间不足', 'Possession ended or became unclear too soon'],
  identity_jump: ['两名防守人的轨迹疑似互换', 'Possible defender tracking ID swap'],
  incomplete_after: ['掩护后四人轨迹不足', 'Incomplete tracks after the pick'],
  ambiguous_response: ['防守反应不够稳定', 'No stable defensive response'],
};

interface Props {
  reads: ScreenRead[];
  diagnostics?: ScreenDiagnostics;
  tracks: TrackMeta[];
  lang: Lang;
  onJump: (time: number, ids: string[]) => void;
}

export function ScreenReads({ reads, diagnostics, tracks, lang, onJump }: Props) {
  const zh = lang === 'zh';
  if (!reads.length) {
    if (!diagnostics) return null;
    const { handler_frames: handler, frontcourt_frames: shared, proximity_frames: close } = diagnostics;
    const issue = !handler ? ['持球人位置不明确', 'Ball handler position unavailable']
      : !shared ? ['前场缺少同框的队友或防守人', 'Missing teammate or defender in the frontcourt']
      : !close ? ['未看到持球人和防守人同时靠近队友', 'No shared proximity to a screener']
      : ['没有连续、清晰的掩护动作', 'No sustained screen motion'];
    return <aside className="space-y-1 border-t border-slate-800 pt-2 text-xs text-slate-400">
      <p>{zh ? '持球掩护待确认' : 'Ball screen unconfirmed'} · {issue[zh ? 0 : 1]}</p>
      <p>{zh ? `可见持球人 ${handler} 帧 · 前场三人同框 ${shared} 帧 · 同时接近 ${close} 帧`
        : `Frames with handler ${handler} · frontcourt trio ${shared} · close together ${close}`}</p>
    </aside>;
  }
  const names = new Map(tracks.map(t => [t.track_id, t.display_name]));
  const label = (value: string) => zh ? formatBilingualLabel(value) : value;
  const title = zh ? '持球掩护复盘' : 'Ball screen review';
  return <section aria-label={title} className="space-y-2 border-t border-slate-800 pt-2 text-xs">
    <h3 className="font-semibold text-slate-200">{title}
      <span className="ml-3 font-normal text-slate-400">{zh ? '轨迹推断 · 点击时间核对对位' : 'Inferred · Compare the matchups'}</span>
    </h3>
    {reads.map(r => {
      const ids = [r.handler, r.screener, r.on_ball_defender, r.screen_defender].filter((id): id is string => !!id);
      const gap = r.rim_gap_ft;
      const distance = Math.abs(gap ?? 0).toFixed(1);
      const position = gap == null ? null : Math.abs(gap) < .5
        ? (zh ? '两人距篮筐相近' : 'Similar distances to rim')
        : (zh ? `防掩护人比掩护人距篮筐${gap > 0 ? '近' : '远'} ${distance} 英尺`
          : `Screen defender ${distance} ft ${gap > 0 ? 'closer to' : 'farther from'} the rim than screener`);
      const stages = [
        { name: zh ? '掩护前' : 'Before', time: r.before_time },
        ...(r.handoff_time == null ? [] : [{ name: zh ? '接球' : 'Receive', time: r.handoff_time }]),
        { name: zh ? '掩护时' : 'Pick', time: r.contact_time },
        { name: zh ? '掩护后' : 'After', time: r.response_time != null && r.duration != null
          ? r.response_time + r.duration / 2 : Math.max(r.after_time, r.end_time) },
      ];
      const roles = zh ? ['持球', '掩护', '领防', '防掩护人'] : ['Handler', 'Screener', 'On ball', 'Screen defender'];
      return <article key={r.contact_time + ':' + r.screener} className="rounded-lg border border-slate-700 bg-slate-950/60 p-3">
        <header className="flex flex-wrap items-center gap-2">
          <strong className="text-cyan-200">{label(r.action)}</strong>
          <span className="text-slate-500">→</span>
          {r.coverage ? <span className="text-amber-200">{label(r.coverage)} · {r.duration?.toFixed(2)}s</span>
            : <span className="text-slate-400">{zh ? '防守待确认' : 'Unconfirmed'} · {r.reason && reasons[r.reason]?.[zh ? 0 : 1]}</span>}
        </header>
        {r.handoff_time != null && <p className="mt-2 text-cyan-200">
          {zh ? '手递手后掩护候选' : 'Possible handoff into screen'} · {names.get(r.screener) ?? r.screener} → {names.get(r.handler) ?? r.handler}
        </p>}
        {!!r.contact_gap_s && <p className="mt-2 text-amber-200">
          {zh ? `中间有遮挡 · 实测 ${r.contact_samples} 帧 · 两次观测间隔 ${r.contact_gap_s.toFixed(2)} 秒`
            : `Occlusion · ${r.contact_samples} observed frames · ${r.contact_gap_s.toFixed(2)}s gap`}
        </p>}
        {r.matchup_samples != null && r.matchup_start_time != null && r.matchup_end_time != null && position &&
          <div className="mt-2 space-y-1 rounded bg-slate-900 p-2 text-slate-300">
            <p>{r.matchup_start_time.toFixed(2)}–{r.matchup_end_time.toFixed(2)}s · {zh
              ? `四人同框 ${r.matchup_samples} 帧` : `${r.matchup_samples} frames with all four players`}</p>
            <p>{position} <span className="text-slate-400">{zh ? '（中位数）' : '(median)'}</span></p>
            {r.post_samples != null && r.post_span_s != null && <p className="text-slate-400">
              {zh ? `掩护后连续同框 ${r.post_samples} 帧 · ${r.post_span_s.toFixed(2)} 秒`
                : `After contact · ${r.post_samples} consecutive frames · ${r.post_span_s.toFixed(2)}s`}
            </p>}
          </div>}
        <div className="my-2 flex flex-wrap gap-x-5 gap-y-1">
          {ids.map((id, i) => <span key={id} className="text-slate-200">
            <span className="mr-1 text-slate-400">{roles[i]}</span>{names.get(id) ?? id}
          </span>)}
        </div>
        <div className="flex flex-wrap gap-2">
          {stages.slice(0, r.post_samples === 0 ? -1 : undefined).map(stage => <button key={stage.name} type="button"
            className="rounded bg-slate-800 px-2.5 py-1.5 text-blue-200 hover:bg-slate-700"
            onClick={() => onJump(stage.time, ids)}>
            {stage.name} <span className="ml-1 font-mono">{stage.time.toFixed(2)}s</span>
          </button>)}
        </div>
      </article>;
    })}
  </section>;
}
