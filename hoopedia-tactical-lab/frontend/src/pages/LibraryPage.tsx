import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertTriangle, Filter, Play, Search } from 'lucide-react';
import { api } from '../api';
import { formatBilingualLabel } from '../i18n';

export const LibraryPage: React.FC = () => {
  const [teams, setTeams] = useState<any[]>([]);
  const [taxonomy, setTaxonomy] = useState<any | null>(null);
  const [result, setResult] = useState<any>({ items: [], sample: {} });
  const [filters, setFilters] = useState({
    team_id: '',
    opponent_id: '',
    player_name: '',
    offensive_alignment: '',
    offensive_system: '',
    offensive_action: '',
    base_defense: '',
    screen_coverage: '',
    review_status: '',
    min_confidence: '',
  });

  const search = async (f = filters) => {
    const res = await api.searchLibrary(f);
    setResult(res);
  };

  useEffect(() => {
    Promise.all([api.listTeams(), api.getTaxonomy()]).then(([tms, tax]) => {
      setTeams(tms);
      setTaxonomy(tax);
    });
    search(filters);
  }, []);

  const updateFilter = (k: keyof typeof filters, v: string) => {
    const next = { ...filters, [k]: v };
    setFilters(next);
    search(next);
  };

  return (
    <div className="mx-auto max-w-7xl space-y-5 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-bold text-white">回合战术库 (Possession Library)</h1>
          <p className="text-xs text-slate-400">按球队、对手、球员、进攻体系/动作、挡拆防守方式、置信度与审核状态检索并连续观看二维战术板</p>
        </div>
        <div className="font-mono text-xs text-slate-400">
          匹配非回放回合: <strong className="text-white">{result.items?.length ?? 0}</strong>
        </div>
      </div>

      {/* Bias warning if highlights present */}
      {result.sample?.bias_warning_zh && (
        <div className="flex items-start gap-2 rounded-xl border border-amber-500/40 bg-amber-950/35 px-4 py-3 text-xs text-amber-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
          <div>{result.sample.bias_warning_zh}</div>
        </div>
      )}

      {/* Multi-facet Filters */}
      <div className="grid grid-cols-2 gap-2.5 rounded-xl border border-slate-800 bg-[#111827] p-4 text-xs sm:grid-cols-3 lg:grid-cols-5">
        <div>
          <label className="mb-1 block text-[10px] text-slate-400">进攻球队</label>
          <select value={filters.team_id} onChange={(e) => updateFilter('team_id', e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-slate-100">
            <option value="">全部球队</option>
            {teams.map((t) => <option key={t.id} value={t.id}>{t.abbreviation} — {t.name}</option>)}
          </select>
        </div>
        <div>
          <label className="mb-1 block text-[10px] text-slate-400">防守对手</label>
          <select value={filters.opponent_id} onChange={(e) => updateFilter('opponent_id', e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-slate-100">
            <option value="">全部对手</option>
            {teams.map((t) => <option key={t.id} value={t.id}>{t.abbreviation} — {t.name}</option>)}
          </select>
        </div>
        <div>
          <label className="mb-1 block text-[10px] text-slate-400">球员姓名</label>
          <div className="relative">
            <Search className="absolute left-2 top-2 h-3.5 w-3.5 text-slate-500" />
            <input
              value={filters.player_name}
              onChange={(e) => updateFilter('player_name', e.target.value)}
              placeholder="如 Jokic..."
              className="w-full rounded border border-slate-700 bg-slate-900 py-1.5 pl-7 pr-2 text-slate-100"
            />
          </div>
        </div>
        <div>
          <label className="mb-1 block text-[10px] text-slate-400">进攻体系 / 战术组合</label>
          <select value={filters.offensive_system} onChange={(e) => updateFilter('offensive_system', e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-slate-100">
            <option value="">全部体系</option>
            {(taxonomy?.taxonomy?.offense?.layer2_system || []).map((x: any) => <option key={x.id} value={x.id}>{x.zh} ({x.id})</option>)}
          </select>
        </div>
        <div>
          <label className="mb-1 block text-[10px] text-slate-400">进攻动作</label>
          <select value={filters.offensive_action} onChange={(e) => updateFilter('offensive_action', e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-slate-100">
            <option value="">全部动作</option>
            {(taxonomy?.taxonomy?.offense?.layer3_actions || []).map((x: any) => <option key={x.id} value={x.id}>{x.zh} ({x.id})</option>)}
          </select>
        </div>
        <div>
          <label className="mb-1 block text-[10px] text-slate-400">基础防守</label>
          <select value={filters.base_defense} onChange={(e) => updateFilter('base_defense', e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-slate-100">
            <option value="">全部防守</option>
            {(taxonomy?.taxonomy?.defense?.layer1_base_defense || []).map((x: any) => <option key={x.id} value={x.id}>{x.zh} ({x.id})</option>)}
          </select>
        </div>
        <div>
          <label className="mb-1 block text-[10px] text-slate-400">挡拆防守方式</label>
          <select value={filters.screen_coverage} onChange={(e) => updateFilter('screen_coverage', e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-slate-100">
            <option value="">全部策略</option>
            {(taxonomy?.taxonomy?.defense?.layer3_screen_coverage || []).map((x: any) => <option key={x.id} value={x.id}>{x.zh} ({x.id})</option>)}
          </select>
        </div>
        <div>
          <label className="mb-1 block text-[10px] text-slate-400">人工审核状态</label>
          <select value={filters.review_status} onChange={(e) => updateFilter('review_status', e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-slate-100">
            <option value="">全部状态</option>
            <option value="confirmed">已确认</option>
            <option value="corrected">已修正</option>
            <option value="unreviewed">待审核</option>
            <option value="indeterminate">无法判断</option>
          </select>
        </div>
        <div>
          <label className="mb-1 block text-[10px] text-slate-400">最低置信评分</label>
          <input
            type="number"
            step="0.1"
            min="0"
            max="1"
            value={filters.min_confidence}
            onChange={(e) => updateFilter('min_confidence', e.target.value)}
            placeholder="0.5"
            className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-slate-100"
          />
        </div>
        <div className="flex items-end">
          <button
            onClick={() => {
              const empty = { team_id: '', opponent_id: '', player_name: '', offensive_alignment: '', offensive_system: '', offensive_action: '', base_defense: '', screen_coverage: '', review_status: '', min_confidence: '' };
              setFilters(empty);
              search(empty);
            }}
            className="flex w-full items-center justify-center gap-1 rounded border border-slate-700 bg-slate-800 py-1.5 text-slate-200 hover:bg-slate-700"
          >
            <Filter className="h-3.5 w-3.5" /> 重置筛选
          </button>
        </div>
      </div>

      {/* Results Table */}
      <div className="overflow-x-auto rounded-xl border border-slate-800 bg-[#111827]">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-slate-800 bg-slate-900/80 text-[11px] uppercase text-slate-400">
            <tr>
              <th className="px-3 py-2.5">回合</th>
              <th className="px-3 py-2.5">来源 / 对阵</th>
              <th className="px-3 py-2.5">阵型 / 体系</th>
              <th className="px-3 py-2.5">进攻动作</th>
              <th className="px-3 py-2.5">防守策略</th>
              <th className="px-3 py-2.5">状态 / 评分</th>
              <th className="px-3 py-2.5 text-right">操作</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {result.items?.map((item: any) => (
              <tr key={item.id} className="hover:bg-slate-900/50">
                <td className="px-3 py-2.5 font-mono">
                  <div className="font-bold text-white">{item.code}</div>
                  <div className="text-[10px] text-slate-400">{item.start_time.toFixed(1)}s–{item.end_time.toFixed(1)}s</div>
                </td>
                <td className="px-3 py-2.5">
                  <div className="font-medium text-slate-200">{item.video_title}</div>
                  <div className="text-[10px] text-slate-400">{item.offensive_team || '?'} vs {item.defensive_team || '?'} · {item.source_type}</div>
                </td>
                <td className="px-3 py-2.5">
                  <div className="text-blue-300">{formatBilingualLabel(item.offensive_alignment)}</div>
                  <div className="text-[10px] text-slate-400">{formatBilingualLabel(item.offensive_system)}</div>
                </td>
                <td className="px-3 py-2.5 text-slate-300">
                  {item.offensive_actions?.length ? item.offensive_actions.join(', ') : '—'}
                </td>
                <td className="px-3 py-2.5">
                  <div className="text-rose-300">{formatBilingualLabel(item.base_defense)}</div>
                  {item.screen_coverage && <div className="text-[10px] text-amber-300">P&R: {formatBilingualLabel(item.screen_coverage)}</div>}
                </td>
                <td className="px-3 py-2.5 font-mono">
                  <span className={`rounded px-1.5 py-0.5 text-[10px] ${item.review_status === 'confirmed' || item.review_status === 'corrected' ? 'bg-emerald-500/20 text-emerald-300' : 'bg-slate-800 text-slate-400'}`}>
                    {item.review_status}
                  </span>
                  {item.tactical_confidence != null && <div className="mt-1 text-[10px] text-slate-400">score {item.tactical_confidence.toFixed(2)}</div>}
                </td>
                <td className="px-3 py-2.5 text-right">
                  <Link
                    to={`/workspace/${item.video_id}?possession=${item.id}`}
                    className="inline-flex items-center gap-1 rounded bg-blue-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-blue-500"
                  >
                    <Play className="h-3 w-3" /> 打开战术板
                  </Link>
                </td>
              </tr>
            ))}
            {!result.items?.length && (
              <tr>
                <td colSpan={7} className="px-4 py-10 text-center text-slate-500">
                  暂无符合条件的回合。上传并分析视频后将自动沉淀至此数据库。
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
