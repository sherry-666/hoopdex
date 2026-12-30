import { TeamFormationSummary } from '../components/FormationReads';
import React, { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { AlertTriangle, Shield, TrendingUp } from 'lucide-react';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { api } from '../api';

export const TeamDnaPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const [teams, setTeams] = useState<any[]>([]);
  const [selectedTeamId, setSelectedTeamId] = useState<string>(searchParams.get('team') || '');
  const [dna, setDna] = useState<any | null>(null);

  useEffect(() => {
    api.listTeams().then((list) => {
      setTeams(list);
      if (!selectedTeamId && list.length > 0) setSelectedTeamId(list[0].id);
    });
  }, []);

  useEffect(() => {
    if (!selectedTeamId) return;
    setSearchParams({ team: selectedTeamId }, { replace: true });
    api.getTeamDna(selectedTeamId).then(setDna).catch(() => setDna(null));
  }, [selectedTeamId]);

  const offSample = dna?.offensive_sample;
  const defSample = dna?.defensive_sample;

  return (
    <div className="mx-auto max-w-7xl space-y-5 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-white">球队战术 DNA (Team Tactical DNA)</h1>
          <p className="text-xs text-slate-400">区分多标签动作频率与互斥终结分布，严格隔离集锦选择偏差与连续完整比赛效率</p>
        </div>
        <select
          value={selectedTeamId}
          onChange={(e) => setSelectedTeamId(e.target.value)}
          className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white"
        >
          {teams.map((t) => (
            <option key={t.id} value={t.id}>{t.abbreviation} — {t.name}</option>
          ))}
        </select>
      </div>

      {(offSample?.bias_warning_zh || defSample?.bias_warning_zh) && (
        <div className="flex items-start gap-2.5 rounded-xl border border-amber-500/40 bg-amber-950/35 px-4 py-3 text-xs text-amber-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
          <div>
            <div className="font-semibold">样本偏差警告 (Sample Selection Bias Guard)</div>
            <p className="mt-0.5">{offSample?.bias_warning_zh || defSample?.bias_warning_zh}</p>
            <p className="mt-1 font-mono text-[11px] text-amber-300/90">
              进攻去重样本: {offSample?.total_possessions_deduped ?? 0}（正式效率合格: {offSample?.eligible_official_possessions ?? 0}） ·
              防守去重样本: {defSample?.total_possessions_deduped ?? 0}（正式效率合格: {defSample?.eligible_official_possessions ?? 0}）
            </p>
          </div>
        </div>
      )}

      {!dna ? (
        <div className="rounded-xl border border-slate-800 bg-[#111827] p-10 text-center text-sm text-slate-400">
          暂无球队战术数据，请先上传并分析视频。
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          {/* OFFENSIVE DNA */}
          <div className="space-y-4 rounded-xl border border-slate-800 bg-[#111827] p-4">
            <div className="flex items-center justify-between">
              <h2 className="flex items-center gap-2 text-sm font-bold text-blue-300">
                <TrendingUp className="h-4 w-4" /> Offensive DNA — {dna.team.abbreviation}
              </h2>
              <span className="font-mono text-[11px] text-slate-400">
                样本 N={offSample.total_possessions_deduped} · 识别覆盖率 {offSample.total_possessions_deduped > 0 && dna.offensive_dna.recognition_coverage != null ? `${(dna.offensive_dna.recognition_coverage * 100).toFixed(0)}%` : '—'}
              </span>
            </div>

            {dna.formation_analysis && <TeamFormationSummary summary={dna.formation_analysis.offense} />}
            <div className="h-56 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={dna.offensive_dna.multi_label_actions.slice(0, 8)} layout="vertical" margin={{ left: 20, right: 20 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis type="number" stroke="#94a3b8" fontSize={11} />
                  <YAxis dataKey="action" type="category" width={130} stroke="#cbd5e1" fontSize={11} />
                  <Tooltip contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', fontSize: 12 }} />
                  <Bar dataKey="occurrences" name="片段出现次数" fill="#3b82f6" radius={[0, 4, 4, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>

            <div className="grid grid-cols-2 gap-3 text-xs">
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <div className="mb-1.5 font-semibold text-slate-300">初始阵型分布 (含 Unknown)</div>
                {dna.offensive_dna.alignments.map((a: any) => (
                  <div key={a.label} className="flex justify-between py-0.5 text-slate-300">
                    <span>{a.label}</span>
                    <span className="font-mono">{a.count} ({a.clip_share != null ? `${(a.clip_share * 100).toFixed(0)}%` : '—'})</span>
                  </div>
                ))}
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <div className="mb-1.5 font-semibold text-slate-300">互斥终结方式分布</div>
                {dna.offensive_dna.mutually_exclusive_finishing.map((f: any) => (
                  <div key={f.label} className="flex justify-between py-0.5 text-slate-300">
                    <span>{f.label}</span>
                    <span className="font-mono">
                      {f.count} {f.official_ppp != null ? `· PPP ${f.official_ppp}` : ''}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>

          {/* DEFENSIVE DNA */}
          <div className="space-y-4 rounded-xl border border-slate-800 bg-[#111827] p-4">
            <div className="flex items-center justify-between">
              <h2 className="flex items-center gap-2 text-sm font-bold text-rose-300">
                <Shield className="h-4 w-4" /> Defensive DNA — {dna.team.abbreviation}
              </h2>
              <span className="font-mono text-[11px] text-slate-400">
                样本 N={defSample.total_possessions_deduped} · 正式 PPP Allowed: {dna.defensive_dna.official_ppp_allowed ?? '未达标/受限'}
              </span>
            </div>

            {dna.formation_analysis && <TeamFormationSummary summary={dna.formation_analysis.defense} />}
            <div className="h-56 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={dna.defensive_dna.screen_coverages.slice(0, 8)} layout="vertical" margin={{ left: 20, right: 20 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis type="number" stroke="#94a3b8" fontSize={11} />
                  <YAxis dataKey="label" type="category" width={130} stroke="#cbd5e1" fontSize={11} />
                  <Tooltip contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', fontSize: 12 }} />
                  <Bar dataKey="count" name="挡拆应对次数" fill="#ef4444" radius={[0, 4, 4, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>

            <div className="grid grid-cols-2 gap-3 text-xs">
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <div className="mb-1.5 font-semibold text-slate-300">基础防守体系</div>
                {dna.defensive_dna.base_defense.map((d: any) => (
                  <div key={d.label} className="flex justify-between py-0.5 text-slate-300">
                    <span>{d.label}</span>
                    <span className="font-mono">{d.count} ({d.clip_share != null ? `${(d.clip_share * 100).toFixed(0)}%` : '—'})</span>
                  </div>
                ))}
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <div className="mb-1.5 font-semibold text-slate-300">协防与防守问题记录</div>
                {dna.defensive_dna.help_defense.map((h: any) => (
                  <div key={h.label} className="flex justify-between py-0.5 text-emerald-300">
                    <span>[协防] {h.label}</span>
                    <span className="font-mono">{h.count}</span>
                  </div>
                ))}
                {dna.defensive_dna.breakdowns.map((b: any) => (
                  <div key={b.label} className="flex justify-between py-0.5 text-amber-300">
                    <span>[漏洞] {b.label}</span>
                    <span className="font-mono">{b.count}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
