import { Repeat } from 'lucide-react';
import type { Lang, PlayBreakdown, TrackingPayload } from '../types';

const patterns = {
  screen_pass: ['持球掩护 → 分球 → 接球投篮', 'Ball screen → Pass → Catch and shoot'],
  screen_return: ['持球掩护 → 回传掩护人 → 接球投篮', 'Ball screen → Return pass → Catch and shoot'],
  screen_shot: ['持球掩护 → 持球人出手', 'Ball screen → Handler shot'],
  catch_shoot: ['传球 → 接球投篮', 'Pass → Catch and shoot'],
  drive_kick: ['突破分球 → 接球投篮', 'Drive and kick → Catch and shoot'],
  handoff: ['手递手 → 接球投篮', 'Handoff → Catch and shoot'],
  extra_pass: ['连续转移 → 接球投篮', 'Extra pass → Catch and shoot'],
};

const roles = {
  screener: ['掩护', 'Screen'],
  handler: ['借掩护持球', 'Ball handler'],
  first_pass: ['发起转移', 'First pass'],
  handoff: ['手递手', 'Handoff'],
  passer: ['传球', 'Pass'],
  shooter: ['出手', 'Shot'],
  screen_defender: ['掩护时距持球人', 'From handler at screen'],
  pass_defender: ['传球时距投手', 'From shooter at pass'],
  shot_defender: ['出手时距投手', 'From shooter at release'],
};

interface Props {
  tracking: TrackingPayload;
  lang: Lang;
  onJump: (time: number, ids: string[]) => void;
  onLoop: (play: PlayBreakdown) => void;
}

export function PlayBreakdowns({ tracking, lang, onJump, onLoop }: Props) {
  const plays = tracking.play_breakdowns;
  if (!plays?.length) return null;
  const zh = lang === 'zh';
  const i = zh ? 0 : 1;
  const names = new Map(tracking.tracks.map(t => [t.track_id, t.display_name]));
  const title = zh ? '攻防配合复盘' : 'Play breakdown';
  return (
    <section aria-label={title} className="space-y-2 border-t border-slate-800 pt-2 text-xs">
      <h3 className="font-semibold text-slate-200">{title}
        <span className="ml-3 text-[11px] font-normal text-slate-400">
          {zh ? '根据动作推断 · 点击角色定位' : 'Inferred from actions · Select a role to seek'}
        </span>
      </h3>
      {plays.map(play => (
        <article key={play.step_ids.join('-')} className="rounded-lg border border-slate-700/70 bg-slate-950/60 px-3 py-2">
          <header className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            <strong className="text-sm text-cyan-200">{patterns[play.kind][i]}</strong>
            {play.catch_to_shot_s != null && <span className="text-slate-300">
              {zh ? '接球到出手' : 'Catch to release'} {play.catch_to_shot_s.toFixed(2)}s
            </span>}
            <span className="text-slate-400">{play.shot_made == null ? (zh ? '命中待确认' : 'Unverified')
              : play.shot_made ? (zh ? '命中' : 'Made') : (zh ? '投失' : 'Missed')}</span>
            <button className="ml-auto flex items-center gap-1.5 rounded bg-slate-800 px-2 py-1 text-cyan-200 hover:bg-slate-700"
              onClick={() => onLoop(play)}>
              <Repeat size={13} />{zh ? '循环这次配合' : 'Loop play'}
              <span className="font-mono text-slate-300">{play.start_time.toFixed(1)}–{play.end_time.toFixed(1)}s</span>
            </button>
          </header>
          {[false, true].map(defense => {
            const items = play.roles.filter(role => (role.distance_ft != null) === defense);
            return (
              <div key={String(defense)} className="mt-2 flex flex-wrap items-center gap-1.5">
                <span className={defense ? 'text-rose-300' : 'text-sky-300'}>
                  {defense ? (zh ? '最近可见防守人' : 'Nearest visible defender') : (zh ? '进攻' : 'Offense')}
                </span>
                {items.map(r => (
                  <button key={r.role} onClick={() => onJump(r.timestamp, r.other_track_id ? [r.track_id, r.other_track_id] : [r.track_id])}
                    className="flex items-center gap-1.5 rounded border border-slate-800 px-2 py-1 text-slate-100 hover:border-cyan-600">
                    <span className="font-mono text-[11px] text-slate-400">{r.timestamp.toFixed(2)}s</span>
                    <span>{names.get(r.track_id)}</span>
                    <span className="text-slate-300">{roles[r.role][i]}</span>
                    {r.distance_ft != null && <span className="text-rose-200">≈ {r.distance_ft.toFixed(1)} ft</span>}
                  </button>
                ))}
                {defense && <span className="text-[11px] text-slate-400">
                  {!items.length ? (zh ? '可见帧不足或对位不明确' : 'Insufficient or ambiguous observations')
                    : zh ? '距离按球场站位估算，无法据此判定防守责任' : 'Estimated spacing only. Assignments unverified.'}
                </span>}
              </div>
            );
          })}
        </article>
      ))}
    </section>
  );
}
