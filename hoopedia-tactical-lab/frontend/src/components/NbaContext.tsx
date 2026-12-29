import type { TacticalStructured } from '../types';

interface Match {
  status: string;
  event?: {
    number: number;
    period: number;
    seconds: number;
    side: 'home' | 'away' | null;
    description: string;
    defense?: {description: string};
    lineup: Record<'away' | 'home', number[] | null>;
  };
}
const reasons: Record<string, string> = {
  missing_clock: '节次或比赛时间不清晰', ambiguous: '有多个候选事件', unmatched: '未找到符合时间和比分的事件', replay: '回放不重复计数',
};

export function NbaContext({ match, roster, teams }: {
  match: Match;
  roster: {nba_player_id: number; full_name: string; jersey_number?: string}[];
  teams: Record<'home' | 'away', string>;
}) {
  const e = match.event;
  const names = new Map(roster.map(p => [p.nba_player_id, p.full_name]));
  return <section className="rounded-xl border border-slate-700 bg-slate-900 px-4 py-3 text-xs leading-relaxed text-slate-300">
    <b className="text-amber-300">NBA 逐回合记录</b>
    {!e ? <span> · {reasons[match.status] ?? '待匹配'}</span> : <>
      <span className="ml-2 font-mono">Q{e.period} {Math.floor(e.seconds / 60)}:{String(Math.floor(e.seconds % 60)).padStart(2, '0')} · #{e.number}</span>
      <span className="ml-2 text-white">{e.side && teams[e.side]} · {e.description} {e.defense?.description}</span>
      <details className="mt-1">
        <summary className="cursor-pointer text-blue-300">查看推算的场上阵容 · {roster.some(p => p.jersey_number) ? '仅用于缩小球衣识别范围' : '名单缺少球衣号码，无法按号码绑定姓名'}</summary>
        {(['away', 'home'] as const).map(side => <p key={side}>
          <b>{teams[side]}</b> · {e.lineup[side]?.map(id => names.get(id) ?? id).join(' / ') ?? '换人证据不足'}
        </p>)}
      </details>
    </>}
  </section>;
}

// Reference diagrams only. A single switch is insufficient evidence for "switch everything".
const diagrams: Record<string, string> = {
  'Horns': 'horns', 'Horns Action': 'horns', 'Triangle Offense': 'triangle-offense',
  'Princeton Offense': 'princeton-offense', 'Delay Action': 'delay', 'Isolation': 'isolation',
  '2-3 Zone': '2-3-zone', '3-2 Zone': '3-2-zone', '1-3-1 Zone': '1-3-1-zone',
  'Full Court Press': 'full-court-press', 'Box-and-One': 'box-and-one', ICE: 'ice',
  'Drop Coverage': 'drop-coverage', 'Deep Drop': 'drop-coverage', Hedge: 'hedge-and-blitz', Blitz: 'hedge-and-blitz',
};

export function PlaybookLinks({ play }: { play: TacticalStructured }) {
  const labels = [play.offense.system, play.offense.alignment, play.offense.finishing_play_type,
    play.defense.formation, play.defense.screen_coverage];
  const links = new Map<string, string>();
  for (const item of labels) {
    if (item?.label && Object.hasOwn(diagrams, item.label)) links.set(diagrams[item.label], item.label);
  }
  if (!links.size) return null;
  return <div className="flex flex-wrap gap-3 text-xs text-slate-400">
    Hoopedia 战术教学图
    {[...links].map(([slug, label]) => <a key={slug} className="text-blue-300 underline"
      href={`https://www.hoopedia.xyz/tactics/${slug}`} target="_blank" rel="noreferrer">{label} ↗</a>)}
  </div>;
}
