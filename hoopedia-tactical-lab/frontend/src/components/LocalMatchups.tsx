import type { Lang, LocalMatchup, TrackMeta } from '../types';
import { formatBilingualLabel } from '../i18n';

const titles = {
  pair_path: ['持球人经过队友', 'Handler passed a teammate'],
  screen_path: ['疑似持球掩护', 'Possible ball screen'],
  two_close: ['两名防守人靠近持球人', 'Two defenders near handler'],
};

interface Props {
  reads: LocalMatchup[];
  tracks: TrackMeta[];
  lang: Lang;
  onJump: (time: number, ids: string[]) => void;
  onLoop: (read: LocalMatchup, ids: string[]) => void;
}

export function LocalMatchups({ reads, tracks, lang, onJump, onLoop }: Props) {
  if (!reads.length) return null;
  const zh = lang === 'zh';
  const names = new Map(tracks.map(t => [t.track_id,
    t.is_confirmed && t.display_name ? t.display_name : 'T' + t.track_num]));
  const name = (id: string) => names.get(id) ?? id;
  const title = zh ? '局部攻防 · 待复核' : 'Local actions · For review';
  return <section aria-label={title} className="space-y-2 border-t border-slate-800 pt-2 text-xs">
    <h3 className="font-semibold text-amber-300">{title}</h3>
    {reads.map(r => {
      const ids = [r.handler, ...(r.screener ? [r.screener] : []), ...r.defenders];
      const response = r.coverage ? (zh ? formatBilingualLabel(r.coverage) : r.coverage)
        : r.kind === 'two_close' ? (zh ? '夹击未确认' : 'Trap unconfirmed')
        : (zh ? '防守应对未知' : 'Coverage unknown');
      return <article key={r.kind + r.focus + r.handler} className="space-y-1 rounded bg-slate-900 p-2 text-slate-300">
        <div className="flex flex-wrap items-center gap-2">
          <button className="font-mono text-sky-300" onClick={() => onJump(r.focus, ids)}>{r.focus.toFixed(2)}s</button>
          <strong>{titles[r.kind][zh ? 0 : 1]}</strong>
          <button className="ml-auto rounded bg-slate-800 px-2 py-1" onClick={() => onLoop(r, ids)}>{zh ? '循环复看' : 'Loop'}</button>
        </div>
        <p>{zh ? '持球 ' : 'Handler '}{name(r.handler)}
          {r.screener && (zh ? ' · 队友 ' : ' · Teammate ') + name(r.screener)}
          {!!r.defenders.length && (zh ? ' · 防守 ' : ' · Defense ') + r.defenders.map(name).join(' / ')}</p>
        <p className="text-slate-400">{zh ? '持球可见 ' : 'Visible control '}{r.controls}/{r.samples}
          {zh ? ' 帧 · ' : ' frames · '}
          {r.response_time != null ? <button className="text-sky-300" onClick={() => onJump(r.response_time!, ids)}>
            {response} {r.response_time.toFixed(2)}s</button> : response}</p>
      </article>;
    })}
  </section>;
}
