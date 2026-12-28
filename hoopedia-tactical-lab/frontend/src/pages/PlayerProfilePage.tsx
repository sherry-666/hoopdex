import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertTriangle, Play, User } from 'lucide-react';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { api } from '../api';
import { formatBilingualLabel } from '../i18n';

export const PlayerProfilePage: React.FC = () => {
  const [players, setPlayers] = useState<any[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [profile, setProfile] = useState<any | null>(null);

  useEffect(() => {
    api.listTrackedPlayers().then((list) => {
      setPlayers(list);
      if (list.length > 0) setSelectedId(list[0].id);
    });
  }, []);

  useEffect(() => {
    if (!selectedId) return;
    api.getPlayerProfile(selectedId).then(setProfile).catch(() => setProfile(null));
  }, [selectedId]);

  return (
    <div className="mx-auto max-w-7xl space-y-5 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-bold text-white">
            <User className="h-5 w-5 text-blue-400" /> 球员战术画像 (Player Tactical Profile)
          </h1>
          <p className="text-xs text-slate-400">展示球员攻防战术角色分布、掩护/顺下/持球组织/协防参与次数及对应视频回合（全部标注样本量与来源）</p>
        </div>
        <select
          value={selectedId}
          onChange={(e) => setSelectedId(e.target.value)}
          className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white"
        >
          {players.map((p) => (
            <option key={p.id} value={p.id}>{p.jersey_number ? `#${p.jersey_number} ` : ''}{p.name}</option>
          ))}
        </select>
      </div>

      {profile?.sample?.bias_warning_zh && (
        <div className="flex items-start gap-2 rounded-xl border border-amber-500/40 bg-amber-950/35 px-4 py-2.5 text-xs text-amber-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
          <span>{profile.sample.bias_warning_zh}（样本量 N={profile.sample.total_possessions_deduped}）</span>
        </div>
      )}

      {!profile ? (
        <div className="rounded-xl border border-slate-800 bg-[#111827] p-10 text-center text-sm text-slate-400">
          暂无追踪球员数据。请在分析工作台中运行追踪并绑定球员姓名。
        </div>
      ) : (
        <>
          {/* Summary Counters */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
            {[
              ['参与回合', profile.summary_counts.possessions_involved],
              ['持球发起', profile.summary_counts.ball_handler_possessions],
              ['掩护次数', profile.summary_counts.screener_count],
              ['顺下次数', profile.summary_counts.roller_count],
              ['无球空切', profile.summary_counts.cutter_count],
              ['高位组织', profile.summary_counts.playmaker_count],
              ['协防参与', profile.summary_counts.help_defense_count],
            ].map(([lbl, val]) => (
              <div key={String(lbl)} className="rounded-xl border border-slate-800 bg-[#111827] p-3">
                <div className="text-[11px] text-slate-400">{lbl}</div>
                <div className="mt-1 font-mono text-xl font-bold text-white">{val}</div>
              </div>
            ))}
          </div>

          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <div className="rounded-xl border border-slate-800 bg-[#111827] p-4">
              <h2 className="mb-3 text-sm font-bold text-blue-300">进攻战术角色分布 (样本 N={profile.summary_counts.possessions_involved})</h2>
              <div className="h-56">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={profile.offensive_roles} layout="vertical" margin={{ left: 20, right: 20 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis type="number" stroke="#94a3b8" fontSize={11} />
                    <YAxis dataKey="role" type="category" width={140} stroke="#cbd5e1" fontSize={11} />
                    <Tooltip contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', fontSize: 12 }} />
                    <Bar dataKey="count" name="回合数" fill="#3b82f6" radius={[0, 4, 4, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="rounded-xl border border-slate-800 bg-[#111827] p-4">
              <h2 className="mb-3 text-sm font-bold text-rose-300">防守战术角色分布 & 常见挡拆搭档</h2>
              <div className="h-44">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={profile.defensive_roles} layout="vertical" margin={{ left: 20, right: 20 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis type="number" stroke="#94a3b8" fontSize={11} />
                    <YAxis dataKey="role" type="category" width={140} stroke="#cbd5e1" fontSize={11} />
                    <Tooltip contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', fontSize: 12 }} />
                    <Bar dataKey="count" name="回合数" fill="#ef4444" radius={[0, 4, 4, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
              {profile.common_pnr_partners?.length > 0 && (
                <div className="mt-3 flex flex-wrap gap-2 text-xs">
                  <span className="text-slate-400">挡拆搭档:</span>
                  {profile.common_pnr_partners.map((pt: any) => (
                    <span key={pt.player_name} className="rounded bg-slate-800 px-2 py-0.5 text-slate-200">
                      {pt.player_name} ({pt.count})
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Linked Clips */}
          <div className="rounded-xl border border-slate-800 bg-[#111827] p-4">
            <h2 className="mb-3 text-sm font-bold text-slate-200">关联战术片段 ({profile.clips.length})</h2>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {profile.clips.map((c: any) => (
                <Link
                  key={c.possession_id}
                  to={`/workspace/${c.video_id}?possession=${c.possession_id}`}
                  className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-900/70 p-3 text-xs hover:border-blue-500"
                >
                  <div>
                    <div className="font-mono font-bold text-white">{c.code} ({c.start_time.toFixed(1)}s–{c.end_time.toFixed(1)}s)</div>
                    <div className="mt-1 text-[11px] text-blue-300">{c.roles.map((r: string) => formatBilingualLabel(r)).join(', ')}</div>
                  </div>
                  <Play className="h-4 w-4 text-slate-400" />
                </Link>
              ))}
            </div>
          </div>
        </>
      )}
    </div>
  );
};
