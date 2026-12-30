import type { Lang, TrackMeta } from '../types';

type Props = {
  lang: Lang;
  track: Pick<TrackMeta, 'is_confirmed' | 'player_id' | 'jersey_number' | 'ocr_votes'>;
};

export function IdentityStatus({ track, lang }: Props) {
  const zh = lang === 'zh';
  if (track.is_confirmed) return <span className="text-[10px] text-emerald-400">{zh ? '已确认' : 'Confirmed'}</span>;
  const status = track.player_id ? (zh ? '姓名候选' : 'Possible name')
    : track.jersey_number ? (zh ? '号码候选' : 'Possible number') : (zh ? '身份未知' : 'Unknown');
  return <span className="shrink-0 text-[10px] text-amber-400">{status}</span>;
}

export function JerseyEvidence({ track, lang }: Props) {
  const votes = Object.entries(track.ocr_votes ?? {}).filter(([, value]) => value > 0).sort((a, b) => b[1] - a[1]);
  if (track.is_confirmed || !votes.length) return null;
  const zh = lang === 'zh';
  return (
    <div className="rounded-md bg-slate-900 px-2 py-1.5 leading-5 text-slate-300">
      <div>{zh ? '球衣号码读数' : 'Jersey readings'}</div>
      <div className="flex flex-wrap gap-x-3 font-mono">
        {votes.map(([number, weight]) => (
          <span key={number} className={number === track.jersey_number ? 'text-amber-300' : ''}>
            #{number} × {Number(weight.toFixed(3))}
          </span>
        ))}
      </div>
      <div className="text-[11px] text-slate-400">
        {zh ? '票数可能按清晰度加权。请对照画面和当场名单核实身份。'
          : 'Votes may be weighted. Check the footage and game roster before confirming.'}
      </div>
    </div>
  );
}
