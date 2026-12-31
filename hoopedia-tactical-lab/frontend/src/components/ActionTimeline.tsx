import type { ActionStep, Lang } from '../types';

interface Props {
  steps: ActionStep[];
  time: number;
  lang: Lang;
  onJump: (time: number, ids: string[]) => void;
}

export function ActionTimeline({ steps, time, lang, onJump }: Props) {
  if (!steps.length) return null;
  const zh = lang === 'zh';
  const title = zh ? '回合动作' : 'Play by play';
  return (
    <section aria-label={title} className="border-t border-slate-800 pt-2">
      <div className="mb-1.5 flex items-baseline gap-3 text-xs">
        <h3 className="font-semibold text-slate-200">{title}</h3>
        <span className="text-[11px] text-slate-400">
          {zh ? '点击动作定位画面并高亮球员' : 'Select a play to pause and highlight the players'}
        </span>
      </div>
      <ol className="flex max-h-40 flex-wrap gap-1.5 overflow-y-auto">
        {steps.map(step => {
          const active = time >= step.start_time && time < Math.max(step.end_time, step.start_time + 0.1);
          const ids = [step.actor_track_id, step.target_track_id].filter((id): id is string => !!id);
          const unassigned = step.action === 'shot' && !step.actor_track_id && step.actor === 'Unknown';
          const result = step.details.shot_made;
          const label = zh ? step.label_zh : step.action === 'shot'
            ? [step.details.shot_type || 'Shot', step.details.shot_zone,
               result == null ? 'Unverified' : result ? 'Made' : 'Missed'].filter(Boolean).join(' · ')
            : step.action.replaceAll('_', ' ');
          return (
            <li key={step.seq}>
              <button type="button" title={step.evidence} aria-current={active ? 'time' : undefined}
                onClick={() => onJump(step.start_time, ids)}
                className={`flex flex-wrap items-center gap-2 rounded-md border px-2.5 py-1.5 text-left text-xs transition-colors ${
                  active ? 'border-cyan-500 bg-cyan-950 text-white' : 'border-slate-700 bg-slate-900 text-slate-200 hover:border-slate-500'
                }`}>
                <span className="font-mono text-[11px] tabular-nums text-slate-400">{step.start_time.toFixed(2)}s</span>
                {unassigned
                  ? <span className="font-medium text-amber-200">{zh ? '出手人未知' : 'Shooter unknown'}</span>
                  : <span className="font-medium">{step.actor}</span>}
                <span className={step.action === 'shot' ? 'text-rose-300' : step.action === 'pass' ? 'text-amber-300' : 'text-cyan-300'}>{label}</span>
                {step.target && <span>→ {step.target}</span>}
              </button>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
