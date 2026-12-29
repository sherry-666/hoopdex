import React, { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Activity, CheckCircle2, Clock, Cpu, Film, Trash2, Upload, Users } from 'lucide-react';
import { api } from '../api';
import { UploadVideoModal } from '../components/UploadVideoModal';
import { t } from '../i18n';
import { useLabStore } from '../store';

export const DashboardPage: React.FC = () => {
  const { lang } = useLabStore();
  const navigate = useNavigate();
  const [data, setData] = useState<any | null>(null);
  const [sysStatus, setSysStatus] = useState<any | null>(null);
  const [showUpload, setShowUpload] = useState(false);
  const [trainingMl, setTrainingMl] = useState(false);
  const [mlMessage, setMlMessage] = useState<string | null>(null);

  const load = async () => {
    const [d, s] = await Promise.all([api.getDashboard(), api.getSystemStatus()]);
    setData(d);
    setSysStatus(s);
  };

  const handleTrainLocalMl = async () => {
    setTrainingMl(true);
    setMlMessage(null);
    try {
      const res = await api.trainLocalMl();
      setMlMessage(res.message);
      await load();
    } catch (err: any) {
      setMlMessage(err.message);
    } finally {
      setTrainingMl(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleUploaded = async (video: any, autoProcess: boolean) => {
    setShowUpload(false);
    let job;
    if (autoProcess) {
      job = await api.processVideo(video.id, {
        mode: video.processing_mode || 'balanced',
        auto_segment: video.source_type === 'HIGHLIGHTS',
        auto_calibrate: true,
        run_ocr: true,
        run_ball_tracking: true,
        run_tactical_rules: true,
        run_gemini: false,
      });
    }
    navigate(`/workspace/${video.id}`, { state: { job } });
  };

  const handleDelete = async (e: React.MouseEvent, id: string) => {
    e.preventDefault();
    e.stopPropagation();
    if (!window.confirm('确认永久删除该视频及所有衍生追踪、标定与分析数据吗？')) return;
    await api.deleteVideo(id);
    load();
  };

  const counts = data?.counts || {
    videos: 0,
    possessions_total: 0,
    possessions_analyzed: 0,
    possessions_reviewed: 0,
    possessions_pending_review: 0,
    teams: 0,
  };
  const apiUsage = data?.api_usage || {};

  return (
    <div className="mx-auto max-w-7xl space-y-6 p-5">
      {/* Hero Bar */}
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-800 bg-gradient-to-r from-[#111a2e] via-[#131d33] to-[#0e1628] p-6">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-white">{t(lang, 'brand')}</h1>
          <p className="mt-1 text-sm text-slate-400">
            {t(lang, 'subtitle')} · 本地视觉检测 ({sysStatus?.active_detector?.model_name || 'YOLOX-S ONNX'}) + 真实二维动态战术板 + 分层攻防分析
          </p>
        </div>
        <button
          onClick={() => setShowUpload(true)}
          className="flex items-center gap-2 rounded-xl bg-blue-600 px-5 py-3 text-sm font-semibold text-white shadow-lg shadow-blue-600/25 hover:bg-blue-500"
        >
          <Upload className="h-4 w-4" /> {t(lang, 'upload_video')}
        </button>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-800 bg-[#111827] p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>{t(lang, 'analyzed_possessions')}</span>
            <Activity className="h-4 w-4 text-blue-400" />
          </div>
          <div className="mt-2 font-mono text-2xl font-bold text-white">{counts.possessions_analyzed}</div>
          <div className="mt-1 text-[11px] text-slate-500">总非回放回合: {counts.possessions_total}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-[#111827] p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>{t(lang, 'reviewed_possessions')}</span>
            <CheckCircle2 className="h-4 w-4 text-emerald-400" />
          </div>
          <div className="mt-2 font-mono text-2xl font-bold text-emerald-300">{counts.possessions_reviewed}</div>
          <div className="mt-1 text-[11px] text-slate-500">Human-in-the-loop 已验证</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-[#111827] p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>{t(lang, 'pending_review')}</span>
            <Clock className="h-4 w-4 text-amber-400" />
          </div>
          <div className="mt-2 font-mono text-2xl font-bold text-amber-300">{counts.possessions_pending_review}</div>
          <div className="mt-1 text-[11px] text-slate-500">点击进入工作台复核</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-[#111827] p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>{t(lang, 'api_usage')}</span>
            <Cpu className="h-4 w-4 text-purple-400" />
          </div>
          <div className="mt-2 text-base font-bold text-white">
            {apiUsage.configured ? `$${Number(apiUsage.daily_spend_usd || 0).toFixed(4)} / $${apiUsage.max_daily_usd}` : '本地模式 (未配 Key)'}
          </div>
          <div className="mt-1 text-[11px] text-slate-500">
            {sysStatus?.active_detector?.license || 'Apache-2.0 / MIT'}
          </div>
        </div>
      </div>

      {/* Recent Videos Grid */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="space-y-3 lg:col-span-8">
          <div className="flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-sm font-bold text-slate-200">
              <Film className="h-4 w-4 text-blue-400" /> {t(lang, 'recent_videos')}
            </h2>
            <Link to="/library" className="text-xs text-blue-400 hover:underline">查看完整回合库 →</Link>
          </div>
          {!data?.recent_videos?.length ? (
            <div className="rounded-xl border border-dashed border-slate-700 bg-[#111827]/60 p-10 text-center text-sm text-slate-400">
              暂无比赛视频。点击右上角「{t(lang, 'upload_video')}」上传一段 NBA 集锦或单回合视频开始二维战术重建。
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {data.recent_videos.map((v: any) => (
                <Link
                  key={v.id}
                  to={`/workspace/${v.id}`}
                  className="group overflow-hidden rounded-xl border border-slate-800 bg-[#111827] transition hover:border-blue-500/60"
                >
                  <div className="relative aspect-video bg-slate-950">
                    <img
                      src={`/api/videos/${v.id}/thumbnail`}
                      alt={v.title}
                      className="h-full w-full object-cover opacity-90 transition group-hover:opacity-100"
                      onError={(e) => {
                        (e.currentTarget as HTMLImageElement).style.display = 'none';
                      }}
                    />
                    <span className="absolute left-2 top-2 rounded bg-black/75 px-2 py-0.5 font-mono text-[10px] text-amber-300">
                      {v.source_type}
                    </span>
                    <button
                      onClick={(e) => handleDelete(e, v.id)}
                      className="absolute right-2 top-2 rounded bg-black/75 p-1.5 text-slate-400 hover:text-rose-400"
                      title="删除视频与衍生数据"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                  <div className="p-3">
                    <div className="truncate font-semibold text-white">{v.title}</div>
                    <div className="mt-1 flex items-center justify-between font-mono text-[11px] text-slate-400">
                      <span>{v.width}×{v.height} · {(v.duration_seconds || 0).toFixed(1)}s</span>
                      <span className="text-blue-300">{v.possession_count} 回合 · {v.status}</span>
                    </div>
                  </div>
                </Link>
              ))}
            </div>
          )}
        </div>

        {/* Right Sidebar: Teams & Recent Jobs */}
        <div className="space-y-4 lg:col-span-4">
          <div className="rounded-xl border border-slate-800 bg-[#111827] p-4">
            <h2 className="mb-3 flex items-center gap-2 text-sm font-bold text-slate-200">
              <Users className="h-4 w-4 text-emerald-400" /> {t(lang, 'teams')}
            </h2>
            {!data?.teams?.length ? (
              <p className="text-xs text-slate-500">上传比赛视频时会自动创建球队记录。</p>
            ) : (
              <div className="flex flex-wrap gap-2">
                {data.teams.map((tm: any) => (
                  <Link
                    key={tm.id}
                    to={`/team-dna?team=${tm.id}`}
                    className="flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs hover:border-blue-500"
                  >
                    <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: tm.primary_color }} />
                    <span className="font-mono font-bold text-white">{tm.abbreviation}</span>
                    <span className="text-slate-400">{tm.name}</span>
                  </Link>
                ))}
              </div>
            )}
          </div>

          <div className="rounded-xl border border-emerald-500/30 bg-[#111827] p-4">
            <div className="mb-2 flex items-center justify-between">
              <h2 className="flex items-center gap-1.5 text-sm font-bold text-emerald-300">
                <Cpu className="h-4 w-4" /> 本地战术解读引擎 (Zero-LLM)
              </h2>
              <span className="rounded bg-emerald-500/15 px-2 py-0.5 font-mono text-[10px] text-emerald-300">$0 / 本地 CPU</span>
            </div>
            <p className="text-[11px] leading-relaxed text-slate-400">
              默认使用「事件图谱几何规则 + 教练级 NLG + 自训练时空集成树模型」，无需调用云端 LLM。
            </p>
            <div className="mt-2.5 space-y-1 rounded-lg border border-slate-800 bg-slate-950/70 p-2.5 font-mono text-[11px] text-slate-300">
              <div className="flex justify-between">
                <span className="text-slate-400">已审核训练样本:</span>
                <span>{data?.local_ml?.reviewed_possessions_count ?? 0} / {data?.local_ml?.min_samples_per_target ?? 8} (校准需 {data?.local_ml?.min_samples_for_calibration ?? 24})</span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">自训练模型状态:</span>
                <span className={data?.local_ml?.trained_model ? 'text-emerald-300' : 'text-amber-300'}>
                  {data?.local_ml?.trained_model ? data.local_ml.trained_model.version : '规则引擎运行中 (待积累样本)'}
                </span>
              </div>
              {data?.local_ml?.trained_model?.tasks &&
                Object.entries(data.local_ml.trained_model.tasks)
                  .filter(([, m]: any) => m.trained)
                  .map(([tgt, m]: any) => (
                    <div key={tgt} className="flex justify-between text-[10px] text-cyan-300">
                      <span>{tgt}:</span>
                      <span>CV Macro-F1 {(m.cv_macro_f1 * 100).toFixed(1)}% (N={m.n_samples})</span>
                    </div>
                  ))}
            </div>
            <button
              onClick={handleTrainLocalMl}
              disabled={trainingMl}
              className="mt-3 w-full rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-40"
            >
              {trainingMl ? '正在本地 CPU 训练与交叉验证...' : '使用已审核回合一键本地训练 ML 模型'}
            </button>
            {mlMessage && <p className="mt-2 text-[11px] text-amber-200">{mlMessage}</p>}
          </div>

          <div className="rounded-xl border border-slate-800 bg-[#111827] p-4">
            <h2 className="mb-3 text-sm font-bold text-slate-200">{t(lang, 'active_jobs')}</h2>
            <div className="space-y-2 text-xs">
              {(data?.recent_jobs || []).slice(0, 6).map((j: any) => (
                <div key={j.id} className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5">
                  <div className="flex justify-between">
                    <span className="font-medium text-slate-200">{j.job_type}</span>
                    <span className={`font-mono ${j.status === 'completed' ? 'text-emerald-400' : j.status === 'failed' ? 'text-rose-400' : 'text-blue-400'}`}>
                      {j.status} ({Math.round(j.progress)}%)
                    </span>
                  </div>
                  <div className="mt-1 truncate text-[11px] text-slate-400">{j.message}</div>
                </div>
              ))}
              {!data?.recent_jobs?.length && <p className="text-slate-500">暂无处理任务记录。</p>}
            </div>
          </div>
        </div>
      </div>

      {showUpload && <UploadVideoModal onClose={() => setShowUpload(false)} onUploaded={handleUploaded} />}
    </div>
  );
};
