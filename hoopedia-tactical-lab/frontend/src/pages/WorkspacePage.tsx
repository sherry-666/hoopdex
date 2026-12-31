import { RecoveredBallList, RecoveredBallMarker } from '../components/RecoveredBall';
import { LocalMatchups } from '../components/LocalMatchups';
import { FormationReads } from '../components/FormationReads';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ScreenReads } from '../components/ScreenReads';
import { NbaContext, PlaybookLinks } from '../components/NbaContext';
import { useLocation, useParams, useSearchParams } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Crosshair,
  Download,
  Edit3,
  Layers,
  Maximize2,
  Pause,
  Play,
  Plus,
  Redo2,
  Repeat,
  Scissors,
  Shield,
  SkipBack,
  SkipForward,
  Sparkles,
  Trash2,
  Undo2,
  Users,
} from 'lucide-react';
import { api } from '../api';
import { PlayBreakdowns } from '../components/PlayBreakdowns';
import { ActionTimeline } from '../components/ActionTimeline';
import { CalibrationModal } from '../components/CalibrationModal';
import { TacticalBoardCanvas } from '../components/TacticalBoardCanvas';
import { formatBilingualLabel, t } from '../i18n';
import { useLabStore } from '../store';
import type {
  EditorTool,
  JobStatus,
  PossessionItem,
  TacticalStructured,
  TrackMeta,
  TrackingPayload,
  TrailMode,
} from '../types';

import { IdentityStatus, JerseyEvidence } from '../components/IdentityEvidence';

const SPEEDS = [0.25, 0.5, 1, 1.5, 2];

export const WorkspacePage: React.FC = () => {
  const { videoId } = useParams<{ videoId: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const {
    lang,
    courtTheme,
    setCourtTheme,
    halfCourt,
    setHalfCourt,
    normalizeRight,
    setNormalizeRight,
    selectedTrackId,
    setSelectedTrackId,
    highlightedTrackIds,
    setHighlightedTrackIds,
    editorTool,
    setEditorTool,
    overlays,
    setOverlay,
  } = useLabStore();

  const [videoDetail, setVideoDetail] = useState<any | null>(null);
  const [possessions, setPossessions] = useState<PossessionItem[]>([]);
  const [activePossId, setActivePossId] = useState<string | null>(searchParams.get('possession'));
  const [tracking, setTracking] = useState<TrackingPayload | null>(null);
  const [tacticsResp, setTacticsResp] = useState<any | null>(null);
  const [taxonomy, setTaxonomy] = useState<any | null>(null);

  // Unified Master Playback Clock (HTML5 video is the single clock source!)
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(10);
  const [isPlaying, setIsPlaying] = useState(false);
  const [playbackRate, setPlaybackRate] = useState(1);
  const [loopAB, setLoopAB] = useState<{ enabled: boolean; a: number | null; b: number | null }>({
    enabled: false,
    a: null,
    b: null,
  });
  const [layoutMode, setLayoutMode] = useState<'split' | 'video' | 'board'>('split');
  const [syncRenderMs, setSyncRenderMs] = useState<number>(0);

  // Modals, jobs, and panels
  const [showCalModal, setShowCalModal] = useState(false);
  const [showOverlayMenu, setShowOverlayMenu] = useState(false);
  const [showExportMenu, setShowExportMenu] = useState(false);
  const { state } = useLocation();
  const [activeJob, setActiveJob] = useState<JobStatus | null>(state?.job ?? null);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);
  const [processMode, setProcessMode] = useState<'fast' | 'balanced' | 'high'>('balanced');

  // Identity editor state
  const [editName, setEditName] = useState('');
  const [editJersey, setEditJersey] = useState('');
  const [editSide, setEditSide] = useState<'offense' | 'defense' | 'referee' | 'unknown'>('offense');
  const [editColor, setEditColor] = useState('#2563eb');
  const [mergeTargetId, setMergeTargetId] = useState('');
  const [swapTargetId, setSwapTargetId] = useState('');

  // Human review form state
  const [revStatus, setRevStatus] = useState<'unreviewed' | 'confirmed' | 'corrected' | 'indeterminate'>('confirmed');
  const [revAlign, setRevAlign] = useState('');
  const [revSystem, setRevSystem] = useState('');
  const [revFinish, setRevFinish] = useState('');
  const [revBaseDef, setRevBaseDef] = useState('');
  const [revCov, setRevCov] = useState('');
  const [revPoints, setRevPoints] = useState<string>('');
  const [revComplete, setRevComplete] = useState<string>('null');
  const [revNotes, setRevNotes] = useState('');

  const activePoss = useMemo(
    () => possessions.find((p) => p.id === activePossId) || possessions[0] || null,
    [possessions, activePossId]
  );

  const structured: TacticalStructured | null = tacticsResp?.active?.structured || null;

  // Load video detail & taxonomy
  const loadVideoDetail = useCallback(async () => {
    if (!videoId) return;
    const detail = await api.getVideoDetail(videoId);
    setVideoDetail(detail);
    setPossessions(detail.possessions || []);
    setDuration(detail.video?.duration_seconds || 10);
    if (!activePossId && detail.possessions?.length > 0) {
      const fromUrl = searchParams.get('possession');
      const initial = detail.possessions.find((p: PossessionItem) => p.id === fromUrl) || detail.possessions[0];
      setActivePossId(initial.id);
    }
  }, [videoId, activePossId, searchParams]);

  // A slow refresh (including one after a manual edit) must never replace a
  // different possession's timeline, board or review form.
  const currentPossession = useRef<string | undefined>(undefined);
  const requestNumber = useRef(0);
  const [loadFailed, setLoadFailed] = useState(false);
  const loadPossessionData = useCallback(async (possId: string) => {
    if (possId !== currentPossession.current) return;
    const request = ++requestNumber.current;
    setLoadFailed(false);
    const data = await Promise.all([api.getTracking(possId), api.getTactics(possId)]).catch(() => null);
    if (request !== requestNumber.current || possId !== currentPossession.current) return;
    if (!data) {
      setTracking(null);
      setTacticsResp(null);
      setLoadFailed(true);
      return;
    }
    const [tr, tac] = data;
    setTracking(tr);
    setPossessions(items => items.map(item =>
      item.id === possId ? { ...item, review_status: tac.review_status } : item
    ));
    setTacticsResp(tac);
    const s: TacticalStructured | null = tac?.active?.structured || null;
    setRevStatus(tac?.review_status || 'unreviewed');
    setRevAlign(s?.offense?.alignment?.label || 'Unknown');
    setRevSystem(s?.offense?.system?.label || 'Unknown');
    setRevFinish(s?.offense?.finishing_play_type?.label || 'Unknown');
    setRevBaseDef(s?.defense?.base_defense?.label || 'Unknown');
    setRevCov(s?.defense?.screen_coverage?.label || '');
  }, []);

  useEffect(() => {
    api.getTaxonomy().then(setTaxonomy).catch(() => {});
  }, []);

  useEffect(() => {
    loadVideoDetail();
  }, [loadVideoDetail]);

  useEffect(() => {
    currentPossession.current = activePoss?.id;
    setTracking(null);
    setTacticsResp(null);
    setMergeTargetId('');
    setSwapTargetId('');
    if (activePoss?.id) {
      setHighlightedTrackIds([]);
      setSelectedTrackId(null);
      setLoopAB({ a: null, b: null, enabled: false });
      setSearchParams({ possession: activePoss.id }, { replace: true });
      loadPossessionData(activePoss.id);
      setRevPoints(activePoss.points_scored != null ? String(activePoss.points_scored) : '');
      setRevComplete(activePoss.possession_complete === true ? 'true' : activePoss.possession_complete === false ? 'false' : 'null');
      setRevNotes(activePoss.notes || '');
      if (videoRef.current && (videoRef.current.currentTime < activePoss.start_time || videoRef.current.currentTime > activePoss.end_time)) {
        videoRef.current.currentTime = activePoss.start_time;
        setCurrentTime(activePoss.start_time);
      }
    }
  }, [activePoss?.id]);

  // Sync selected track fields into inspector
  const selectedTrack: TrackMeta | null = useMemo(
    () => tracking?.tracks.find((tr) => tr.track_id === selectedTrackId) || null,
    [tracking, selectedTrackId]
  );

  useEffect(() => {
    if (selectedTrack) {
      setEditName(selectedTrack.display_name);
      setEditJersey(selectedTrack.jersey_number || '');
      setEditSide(selectedTrack.team_side);
      setEditColor(selectedTrack.team_color_hex || (selectedTrack.team_side === 'offense' ? '#2563eb' : selectedTrack.team_side === 'defense' ? '#dc2626' : '#64748b'));
    }
  }, [selectedTrack]);

  // Master rAF clock synchronized strictly to HTML5 <video>.currentTime (ZERO independent timer drift!)
  useEffect(() => {
    let rafId = 0;
    const tick = () => {
      const v = videoRef.current;
      if (v) {
        const ct = v.currentTime;
        setCurrentTime(ct);
        if (loopAB.enabled && loopAB.a != null && loopAB.b != null && ct >= loopAB.b) {
          v.currentTime = loopAB.a;
        }
      }
      if (isPlaying) {
        rafId = requestAnimationFrame(tick);
      }
    };
    if (isPlaying) {
      rafId = requestAnimationFrame(tick);
    }
    return () => cancelAnimationFrame(rafId);
  }, [isPlaying, loopAB]);

  // Poll active background processing job
  useEffect(() => {
    if (!activeJob || ['completed', 'failed', 'cancelled'].includes(activeJob.status)) return;
    const iv = setInterval(async () => {
      try {
        const updated = await api.getJob(activeJob.id);
        setActiveJob(updated);
        if (updated.status === 'completed') {
          setStatusNotice(updated.message || '处理完成');
          await loadVideoDetail();
          if (activePoss?.id) await loadPossessionData(activePoss.id);
        } else if (updated.status === 'failed') {
          setStatusNotice(`处理失败: ${updated.error_message || updated.message}`);
        }
      } catch {
        // ignore transient
      }
    }, 900);
    return () => clearInterval(iv);
  }, [activeJob, activePoss?.id, loadVideoDetail, loadPossessionData]);

  // Playback helpers
  const seekTo = (timeSec: number, highlightIds?: string[]) => {
    const clamped = Math.max(0, Math.min(duration, timeSec));
    if (videoRef.current) {
      videoRef.current.currentTime = clamped;
    }
    setCurrentTime(clamped);
    setHighlightedTrackIds(highlightIds ?? []);
  };

  const jumpToAction = (time: number, ids: string[]) => {
    videoRef.current?.pause();
    setLoopAB(s => ({ ...s, enabled: false }));
    setSelectedTrackId(null);
    seekTo(time, ids);
  };

  const togglePlay = () => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) {
      v.play();
      setIsPlaying(true);
    } else {
      v.pause();
      setIsPlaying(false);
    }
  };

  const stepFrame = (deltaFrames: number) => {
    const v = videoRef.current;
    if (v && !v.paused) {
      v.pause();
      setIsPlaying(false);
    }
    const fps = videoDetail?.video?.fps || 30;
    seekTo(currentTime + deltaFrames / fps);
  };

  const changeSpeed = (rate: number) => {
    setPlaybackRate(rate);
    if (videoRef.current) videoRef.current.playbackRate = rate;
  };

  // Pipeline triggers
  const handleRunTracking = async (forPossOnly = true) => {
    if (!videoId) return;
    setStatusNotice('已启动本地视觉检测与 ByteTrack 追踪任务...');
    const job = await api.processVideo(videoId, {
      mode: processMode,
      possession_id: forPossOnly && activePoss ? activePoss.id : null,
      auto_segment: !forPossOnly,
      auto_calibrate: true,
      run_ocr: true,
      run_ball_tracking: true,
      run_tactical_rules: true,
      run_gemini: false,
    });
    setActiveJob(job);
  };

  const handleRunRules = async () => {
    if (!activePoss) return;
    setStatusNotice('正在运行本地几何规则战术分析...');
    await api.analyzePossession(activePoss.id, { use_rules: true, use_gemini: false });
    await loadPossessionData(activePoss.id);
    setStatusNotice('本地规则战术分析已更新。');
  };

  const handleRunGemini = async () => {
    if (!activePoss) return;
    const est = tacticsResp?.gemini_cost_estimate;
    const gStat = tacticsResp?.gemini_status;
    if (!gStat?.configured) {
      setStatusNotice('Gemini API Key 未配置：本地二维战术板和规则分析完全可用；如需启用 Gemini，请在后端 .env 设置 GEMINI_API_KEY。');
      return;
    }
    const ok = window.confirm(
      `确认将当前回合 (${activePoss.code}) 的关键帧、二维战术板画面与轨迹摘要发送至 Google Gemini (${gStat.model}) 吗？\n预估费用: ~$${est?.estimated_cost_usd?.toFixed(4) ?? '0.0020'} USD（今日剩余预算 $${gStat.daily_remaining_usd?.toFixed(3)}）。`
    );
    if (!ok) return;
    setStatusNotice('正在调用 Gemini 多模态战术分析...');
    const res = await api.analyzePossession(activePoss.id, {
      use_rules: false,
      use_gemini: true,
      confirm_cloud_upload: true,
    });
    setStatusNotice(res?.gemini?.message || 'Gemini 分析完成');
    await loadPossessionData(activePoss.id);
  };

  // Possession operations
  const handleSplitPossession = async () => {
    if (!activePoss) return;
    try {
      const pair = await api.splitPossession(activePoss.id, currentTime);
      await loadVideoDetail();
      if (pair[1]) setActivePossId(pair[1].id);
      setStatusNotice(`已在 t=${currentTime.toFixed(2)}s 拆分回合`);
    } catch (err: any) {
      setStatusNotice(err.message);
    }
  };

  const handleAddPossession = async () => {
    if (!videoId) return;
    const st = Math.max(0, currentTime);
    const et = Math.min(duration, st + 8.0);
    const created = await api.createPossession({
      video_id: videoId,
      start_time: st,
      end_time: Math.max(st + 1.0, et),
      offensive_direction: 'unknown',
    });
    await loadVideoDetail();
    setActivePossId(created.id);
  };

  const [savingContext, setSavingContext] = useState(false);
  const updateContext = async (changes: Partial<PossessionItem>) => {
    if (!activePoss || savingContext) return;
    setSavingContext(true);
    try {
      await api.updatePossession(activePoss.id, changes);
      await loadVideoDetail();
      await loadPossessionData(activePoss.id);
    } catch (error) {
      window.alert(String(error));
    } finally {
      setSavingContext(false);
    }
  };

  const handleToggleReplay = async (p: PossessionItem) => {
    await api.updatePossession(p.id, { is_replay: !p.is_replay });
    await loadVideoDetail();
  };

  const handleManualEdit = async (edit: any) => {
    if (!activePoss) return;
    await api.addManualEdit(activePoss.id, edit);
    await loadPossessionData(activePoss.id);
  };

  const handleSaveIdentity = async () => {
    if (!selectedTrack || !activePoss) return;
    await api.updateTrackIdentity(selectedTrack.track_id, {
      display_name: editName,
      jersey_number: editJersey || null,
      team_side: editSide,
      team_color_hex: editColor,
    });
    await loadPossessionData(activePoss.id);
    setStatusNotice(`已更新 ${editName}（无需重新检测整个视频）`);
  };

  const handleSaveReview = async () => {
    if (!activePoss) return;
    await api.reviewPossession(activePoss.id, {
      review_status: revStatus,
      offensive_alignment: revAlign || undefined,
      offensive_system: revSystem || undefined,
      finishing_play_type: revFinish || undefined,
      base_defense: revBaseDef || undefined,
      screen_coverage: revCov || undefined,
      points_scored: revPoints !== '' ? Number(revPoints) : undefined,
      possession_complete: revComplete === 'true' ? true : revComplete === 'false' ? false : undefined,
      notes: revNotes,
    });
    await loadVideoDetail();
    await loadPossessionData(activePoss.id);
    setStatusNotice('人工审核结果已保存为独立版本。');
  };

  if (!videoId) {
    return (
      <div className="p-8 text-center text-slate-400">
        请先从仪表盘选择一个视频或上传新的篮球视频。
      </div>
    );
  }

  const possIdx = possessions.findIndex((p) => p.id === activePoss?.id);
  const contextBusy = savingContext || !!(activeJob && ['queued', 'running'].includes(activeJob.status));
  const homeTeam = videoDetail?.game?.home_team;
  const awayTeam = videoDetail?.game?.away_team;

  return (
    <div className="flex flex-col gap-3 p-3 lg:p-4">
      {/* TOP BAR: Match Info, Possession Status, Actions */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800 bg-[#111827] px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-sm font-bold text-white">{videoDetail?.video?.title || 'Loading...'}</h1>
          {homeTeam && awayTeam && (
            <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs text-slate-200">
              {homeTeam.abbreviation} vs {awayTeam.abbreviation}
            </span>
          )}
          {activePoss && (
            <span className="rounded bg-blue-500/20 px-2 py-0.5 font-mono text-xs font-semibold text-blue-300">
              {activePoss.code} ({activePoss.start_time.toFixed(1)}s–{activePoss.end_time.toFixed(1)}s)
            </span>
          )}
          {activePoss && (
            <>
              {homeTeam && awayTeam && (
                <label className="flex items-center gap-1 text-xs text-slate-300">
                  进攻方
                  <select aria-label="进攻方" className="rounded border border-slate-700 bg-slate-900 p-1"
                    disabled={contextBusy} value={activePoss.offensive_team_id ?? ''}
                    onChange={e => updateContext({ offensive_team_id: e.target.value || null })}>
                    <option value="">待确认</option>
                    <option value={homeTeam.id}>{homeTeam.abbreviation} · 主队</option>
                    <option value={awayTeam.id}>{awayTeam.abbreviation} · 客队</option>
                  </select>
                </label>
              )}
              <label className="flex items-center gap-1 text-xs text-slate-300">
                进攻方向
                <select aria-label="进攻方向" className="rounded border border-slate-700 bg-slate-900 p-1"
                  disabled={contextBusy} value={activePoss.offensive_direction}
                  onChange={e => updateContext({ offensive_direction: e.target.value as PossessionItem['offensive_direction'] })}>
                  <option value="unknown">待确认</option>
                  <option value="left">← 左篮</option>
                  <option value="right">右篮 →</option>
                </select>
              </label>
            </>
          )}
          {videoDetail?.video?.source_type && (
            <span className={`rounded px-2 py-0.5 text-[11px] font-medium ${videoDetail.video.source_type === 'HIGHLIGHTS' ? 'bg-amber-500/20 text-amber-300' : 'bg-emerald-500/20 text-emerald-300'}`}>
              {videoDetail.video.source_type}
            </span>
          )}
          <span className="font-mono text-[11px] text-slate-400">
            {t(lang, 'sync_master')} · render {syncRenderMs.toFixed(1)}ms
          </span>
        </div>

        {/* Action Toolbar */}
        <div className="flex flex-wrap items-center gap-1.5">
          <select
            value={processMode}
            onChange={(e) => setProcessMode(e.target.value as any)}
            className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200"
            title="CV Processing Preset"
          >
            <option value="fast">Fast</option>
            <option value="balanced">Balanced</option>
            <option value="high">High Accuracy</option>
          </select>

          <button
            onClick={() => setShowCalModal(true)}
            className="flex items-center gap-1 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-2.5 py-1 text-xs font-medium text-cyan-200 hover:bg-cyan-500/25"
          >
            <Crosshair className="h-3.5 w-3.5" /> {t(lang, 'calibrate_court')}
          </button>

          <button
            onClick={() => handleRunTracking(true)}
            className="flex items-center gap-1 rounded-md bg-blue-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-blue-500"
          >
            <Activity className="h-3.5 w-3.5" /> {t(lang, 'run_tracking')}
          </button>

          <button
            onClick={handleRunRules}
            className="flex items-center gap-1 rounded-md bg-emerald-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-emerald-500"
            title="纯本地事件图谱 + 本地 ML 融合战术解读（零 API 费用）"
          >
            <Layers className="h-3.5 w-3.5" /> 本地战术解读 ($0)
          </button>

          <button
            onClick={handleRunGemini}
            className="flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-400 hover:border-purple-500/50 hover:text-purple-200"
            title="可选云端二审（需自配 GEMINI_API_KEY 并确认上传）"
          >
            <Sparkles className="h-3 w-3" /> Gemini (可选)
          </button>

          {/* Export Dropdown */}
          <div className="relative">
            <button
              onClick={() => setShowExportMenu((v) => !v)}
              className="flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-700"
            >
              <Download className="h-3.5 w-3.5" /> {t(lang, 'export_menu')}
            </button>
            {showExportMenu && activePoss && (
              <div className="absolute right-0 z-30 mt-1 w-56 rounded-lg border border-slate-700 bg-[#0d1424] p-1.5 text-xs shadow-xl">
                {[
                  ['mp4_board', '二维战术板动画 MP4'],
                  ['mp4_side_by_side', '原视频 + 战术板左右对比 MP4'],
                  ['png', '当前帧战术板 PNG'],
                  ['json', '当前回合结构化 JSON'],
                  ['actions_json', '回合动作与配合 JSON'],
                  ['game_json', '整场比赛完整 JSON'],
                  ['coords_csv', '球员二维坐标 CSV'],
                  ['stats_csv', '战术统计汇总 CSV'],
                  ['parquet', '修正后轨迹 Parquet'],
                  ['raw_parquet', '原始轨迹 Parquet'],
                  ['report_md', '战术分析报告 Markdown'],
                ].map(([fmt, label]) => (
                  <a
                    key={fmt}
                    href={`/api/export/${activePoss.id}?format=${fmt}&theme=${courtTheme}&timestamp=${currentTime.toFixed(2)}`}
                    target="_blank"
                    rel="noreferrer"
                    onClick={() => setShowExportMenu(false)}
                    className="block rounded px-2.5 py-1.5 text-slate-200 hover:bg-slate-800"
                  >
                    {label}
                  </a>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      {activePoss && videoDetail?.nba_matches?.[activePoss.id] && (
        <NbaContext match={videoDetail.nba_matches[activePoss.id]} roster={videoDetail.roster}
          teams={{ home: homeTeam?.abbreviation, away: awayTeam?.abbreviation }} />
      )}
      {structured && <PlaybookLinks play={structured} />}

      {/* Live Job Progress & Status Banner */}
      {(activeJob && ['queued', 'running'].includes(activeJob.status)) && (
        <div className="rounded-lg border border-blue-500/40 bg-blue-950/40 px-4 py-2 text-xs">
          <div className="mb-1 flex items-center justify-between text-blue-200">
            <span>处理中 [{activeJob.current_stage || 'starting'}]: {activeJob.message}</span>
            <span className="font-mono">{activeJob.progress.toFixed(0)}%</span>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
            <div className="h-full bg-blue-500 transition-all" style={{ width: `${activeJob.progress}%` }} />
          </div>
        </div>
      )}
      {statusNotice && (
        <div className="flex items-center justify-between rounded-lg border border-slate-700 bg-slate-900/90 px-3 py-1.5 text-xs text-slate-200">
          <span>{statusNotice}</span>
          <button onClick={() => setStatusNotice(null)} className="text-slate-400 hover:text-white">×</button>
        </div>
      )}

      {/* MAIN DUAL VIEWPORT: Left Original Video | Right 2D Animated Tactical Board */}
      <div className={`grid gap-3 ${layoutMode === 'split' ? 'grid-cols-1 lg:grid-cols-2' : 'grid-cols-1'}`}>
        {/* LEFT: Original Video Player */}
        {/* Keep the video mounted as the playback clock in board-only mode. */}
        <div className={layoutMode === 'board' ? 'hidden' : 'flex flex-col overflow-hidden rounded-xl border border-slate-800 bg-[#0d1424]'}>
            <div className="flex items-center justify-between border-b border-slate-800 px-3 py-1.5 text-xs">
              <span className="font-semibold text-slate-200">{t(lang, 'original_video')}</span>
              <div className="flex items-center gap-2 text-[11px] text-slate-400">
                <span>{videoDetail?.video?.width}×{videoDetail?.video?.height} · {videoDetail?.video?.fps}fps</span>
                <button
                  onClick={() => setLayoutMode(layoutMode === 'video' ? 'split' : 'video')}
                  className="rounded p-1 hover:bg-slate-800 hover:text-white"
                  title="切换全屏原视频"
                >
                  <Maximize2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
            <div className="relative flex aspect-video items-center justify-center bg-black">
              <video
                ref={videoRef}
                src={`/api/videos/${videoId}/stream`}
                playsInline
                onLoadedMetadata={(e) => setDuration(e.currentTarget.duration || duration)}
                onTimeUpdate={(e) => {
                  if (!isPlaying) setCurrentTime(e.currentTarget.currentTime);
                }}
                onPlay={() => setIsPlaying(true)}
                onPause={() => setIsPlaying(false)}
                onEnded={e => {
                  if (loopAB.enabled && loopAB.a != null && loopAB.b != null && loopAB.a < loopAB.b) {
                    e.currentTarget.currentTime = loopAB.a;
                    e.currentTarget.play().catch(() => setIsPlaying(false));
                  } else setIsPlaying(false);
                }}
                onClick={togglePlay}
                className="h-full w-full cursor-pointer object-contain"
              />
              {tracking && <RecoveredBallMarker ball={tracking.ball} time={currentTime}
                width={videoDetail?.video?.width} height={videoDetail?.video?.height} />}
            </div>
        </div>

        {/* RIGHT: 2D Animated Tactical Board */}
        {layoutMode !== 'video' && (
          <div className="flex flex-col overflow-hidden rounded-xl border border-slate-800 bg-[#0d1424]">
            <div className="flex flex-wrap items-center justify-between gap-1.5 border-b border-slate-800 px-3 py-1.5 text-xs">
              <span className="font-semibold text-slate-200">{t(lang, 'tactical_board_2d')}</span>
              <div className="flex flex-wrap items-center gap-1.5">
                <select
                  value={courtTheme}
                  onChange={(e) => setCourtTheme(e.target.value as any)}
                  className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[11px] text-slate-200"
                >
                  <option value="dark">{t(lang, 'theme_dark')}</option>
                  <option value="wood">{t(lang, 'theme_wood')}</option>
                  <option value="whiteboard">{t(lang, 'theme_whiteboard')}</option>
                </select>
                <button
                  onClick={() => setHalfCourt(!halfCourt)}
                  className={`rounded border px-2 py-0.5 text-[11px] ${halfCourt ? 'border-blue-500 bg-blue-500/20 text-blue-200' : 'border-slate-700 text-slate-300'}`}
                >
                  {halfCourt ? t(lang, 'half_court') : t(lang, 'full_court')}
                </button>
                <button
                  onClick={() => setNormalizeRight(!normalizeRight)}
                  className={`rounded border px-2 py-0.5 text-[11px] ${normalizeRight ? 'border-blue-500 bg-blue-500/20 text-blue-200' : 'border-slate-700 text-slate-300'}`}
                >
                  {t(lang, 'auto_orient')}
                </button>
                <div className="relative">
                  <button
                    onClick={() => setShowOverlayMenu((v) => !v)}
                    className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] text-slate-200 hover:bg-slate-700"
                  >
                    Overlay 开关
                  </button>
                  {showOverlayMenu && (
                    <div className="absolute right-0 z-30 mt-1 w-60 space-y-1.5 rounded-lg border border-slate-700 bg-[#0d1424] p-3 text-xs shadow-2xl">
                      <div className="flex items-center justify-between">
                        <span className="text-slate-300">轨迹长度</span>
                        <select
                          value={overlays.trailMode}
                          onChange={(e) => setOverlay('trailMode', e.target.value as TrailMode)}
                          className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[11px]"
                        >
                          <option value="off">关闭</option>
                          <option value="1s">最近 1 秒</option>
                          <option value="3s">最近 3 秒</option>
                          <option value="5s">最近 5 秒</option>
                          <option value="full">完整回合</option>
                        </select>
                      </div>
                      {(
                        [
                          ['showNames', '球员姓名'],
                          ['showNumbers', '球衣号码'],
                          ['showBallPath', '持球/篮球路线'],
                          ['showPassPaths', '传球路径 (虚线估算)'],
                          ['showShotPaths', '投篮路径'],
                          ['showScreens', '掩护位置标记'],
                          ['showMatchups', '防守对位连线'],
                          ['showHelpVectors', '切入/突破/协防路线'],
                          ['showOpenShooters', '空位射手高亮'],
                          ['showSpacing', '球员间距 (ft)'],
                          ['showSpacingHull', '进攻空间凸包'],
                          ['showDefCoverageEstimate', '防守覆盖示意 (分析估计)'],
                          ['showCameraFrustum', '摄像机可见范围'],
                        ] as const
                      ).map(([k, lbl]) => (
                        <label key={k} className="flex cursor-pointer items-center justify-between text-slate-300">
                          <span>{lbl}</span>
                          <input
                            type="checkbox"
                            checked={Boolean(overlays[k])}
                            onChange={(e) => setOverlay(k, e.target.checked)}
                          />
                        </label>
                      ))}
                    </div>
                  )}
                </div>
                <button
                  onClick={() => setLayoutMode(layoutMode === 'board' ? 'split' : 'board')}
                  className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
                  title="切换全屏二维战术板"
                >
                  <Maximize2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            <div className="aspect-video w-full p-2">
              {!tracking ? (
                <div className="flex h-full items-center justify-center gap-3 text-sm text-slate-400" role="status">
                  {!activePoss ? '请选择回合' : loadFailed ? (
                    <>
                      无法读取本回合数据
                      <button className="text-cyan-300 underline" onClick={() => loadPossessionData(activePoss.id)}>重试</button>
                    </>
                  ) : '正在加载回合数据…'}
                </div>
              ) : <TacticalBoardCanvas
                tracking={tracking}
                currentTime={currentTime}
                theme={courtTheme}
                halfCourt={halfCourt}
                normalizeRight={normalizeRight}
                overlays={overlays}
                selectedTrackId={selectedTrackId}
                highlightedTrackIds={highlightedTrackIds}
                editorTool={editorTool}
                onSelectTrack={setSelectedTrackId}
                onManualEdit={handleManualEdit}
                onSyncReport={setSyncRenderMs}
              />}
            </div>

            {/* Manual Tactical Editor Mini-Bar */}
            <div className="flex flex-wrap items-center justify-between gap-1 border-t border-slate-800 bg-slate-950/60 px-2.5 py-1.5 text-[11px]">
              <div className="flex flex-wrap items-center gap-1">
                <span className="mr-1 flex items-center gap-1 text-slate-400"><Edit3 className="h-3 w-3" /> 编辑器:</span>
                {(
                  [
                    ['select', '点选'],
                    ['move_player', '拖球员'],
                    ['move_ball', '拖篮球'],
                    ['add_player', '加球员'],
                    ['delete_player', '删目标'],
                    ['draw_move', '跑位箭头'],
                    ['draw_pass', '传球箭头'],
                    ['mark_screen', '掩护'],
                    ['circle_breakdown', '圈漏洞'],
                    ['text_note', '文字注释'],
                  ] as [EditorTool, string][]
                ).map(([tool, lbl]) => (
                  <button
                    key={tool}
                    onClick={() => setEditorTool(tool)}
                    className={`rounded px-2 py-0.5 ${editorTool === tool ? 'bg-amber-500 font-semibold text-slate-950' : 'bg-slate-800/80 text-slate-300 hover:bg-slate-700'}`}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-1">
                <button
                  onClick={async () => {
                    if (!activePoss) return;
                    await api.undoManualEdit(activePoss.id);
                    await loadPossessionData(activePoss.id);
                  }}
                  className="rounded bg-slate-800 p-1 text-slate-300 hover:bg-slate-700"
                  title="撤销人工编辑"
                >
                  <Undo2 className="h-3.5 w-3.5" />
                </button>
                <button
                  onClick={async () => {
                    if (!activePoss) return;
                    await api.redoManualEdit(activePoss.id);
                    await loadPossessionData(activePoss.id);
                  }}
                  className="rounded bg-slate-800 p-1 text-slate-300 hover:bg-slate-700"
                  title="重做人工编辑"
                >
                  <Redo2 className="h-3.5 w-3.5" />
                </button>
                <span className="ml-1 font-mono text-[10px] text-slate-400">
                  修正记录: {tracking?.manual_corrections_count ?? 0}
                </span>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* SYNCHRONIZED TRANSPORT & TIMELINE BAR */}
      <div className="rounded-xl border border-slate-800 bg-[#111827] px-4 py-2.5">
        <div className="mb-2 flex items-center gap-3">
          <span className="w-16 font-mono text-xs text-cyan-300 tabular-nums">{currentTime.toFixed(2)}s</span>
          <div className="relative flex-1">
            <input
              type="range"
              min={0}
              max={Math.max(0.1, duration)}
              step={0.02}
              value={currentTime}
              onChange={(e) => seekTo(parseFloat(e.target.value))}
              className="h-2 w-full cursor-pointer accent-blue-500"
            />
            {/* Event markers overlaid on timeline */}
            <div className="pointer-events-none relative h-2 w-full">
              {(tracking?.events || []).map((ev) => (
                <div
                  key={ev.id}
                  style={{ left: `${Math.min(100, (ev.start_time / Math.max(0.1, duration)) * 100)}%` }}
                  title={`${ev.event_type} @ ${ev.start_time}s`}
                  className={`absolute top-0 h-2 w-1.5 -translate-x-1/2 rounded-full ${
                    ev.event_type === 'pass' ? 'bg-amber-400' : ev.event_type === 'screen' ? 'bg-cyan-400' : 'bg-rose-400'
                  }`}
                />
              ))}
            </div>
          </div>
          <span className="w-16 text-right font-mono text-xs text-slate-400 tabular-nums">{duration.toFixed(2)}s</span>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              onClick={() => possIdx > 0 && setActivePossId(possessions[possIdx - 1].id)}
              disabled={possIdx <= 0}
              className="rounded border border-slate-700 bg-slate-800 px-2 py-1 text-slate-200 disabled:opacity-35"
              title="上一回合"
            >
              <SkipBack className="h-3.5 w-3.5" />
            </button>
            <button onClick={() => seekTo(currentTime - 0.5)} className="rounded bg-slate-800 px-2 py-1 text-slate-200 hover:bg-slate-700">-0.5s</button>
            <button onClick={() => stepFrame(-1)} className="rounded bg-slate-800 px-2 py-1 text-slate-200 hover:bg-slate-700" title="上一帧">
              <ChevronLeft className="h-3.5 w-3.5" />
            </button>
            <button
              onClick={togglePlay}
              className="flex items-center gap-1 rounded-md bg-blue-600 px-3.5 py-1 font-semibold text-white hover:bg-blue-500"
            >
              {isPlaying ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
              {isPlaying ? '暂停' : '同步播放'}
            </button>
            <button onClick={() => stepFrame(1)} className="rounded bg-slate-800 px-2 py-1 text-slate-200 hover:bg-slate-700" title="下一帧">
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
            <button onClick={() => seekTo(currentTime + 0.5)} className="rounded bg-slate-800 px-2 py-1 text-slate-200 hover:bg-slate-700">+0.5s</button>
            <button
              onClick={() => possIdx >= 0 && possIdx < possessions.length - 1 && setActivePossId(possessions[possIdx + 1].id)}
              disabled={possIdx < 0 || possIdx >= possessions.length - 1}
              className="rounded border border-slate-700 bg-slate-800 px-2 py-1 text-slate-200 disabled:opacity-35"
              title="下一回合"
            >
              <SkipForward className="h-3.5 w-3.5" />
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {SPEEDS.map((sp) => (
              <button
                key={sp}
                onClick={() => changeSpeed(sp)}
                className={`rounded px-2 py-1 font-mono ${playbackRate === sp ? 'bg-blue-600 text-white' : 'bg-slate-800 text-slate-300 hover:bg-slate-700'}`}
              >
                {sp}x
              </button>
            ))}
            <span className="mx-1 text-slate-600">|</span>
            <button
              onClick={() => setLoopAB((s) => ({ ...s, a: currentTime }))}
              className="rounded bg-slate-800 px-2 py-1 text-slate-300 hover:bg-slate-700"
            >
              设 A {loopAB.a != null ? `(${loopAB.a.toFixed(1)}s)` : ''}
            </button>
            <button
              onClick={() => setLoopAB((s) => ({ ...s, b: currentTime }))}
              className="rounded bg-slate-800 px-2 py-1 text-slate-300 hover:bg-slate-700"
            >
              设 B {loopAB.b != null ? `(${loopAB.b.toFixed(1)}s)` : ''}
            </button>
            <button
              onClick={() => setLoopAB((s) => ({ ...s, enabled: !s.enabled }))}
              className={`flex items-center gap-1 rounded px-2 py-1 ${loopAB.enabled ? 'bg-amber-500 font-semibold text-slate-950' : 'bg-slate-800 text-slate-300'}`}
            >
              <Repeat className="h-3.5 w-3.5" /> A-B 循环
            </button>
          </div>
        </div>
        <ActionTimeline steps={tracking?.action_sequence ?? []} time={currentTime} lang={lang} onJump={jumpToAction} />
        {tracking && <RecoveredBallList ball={tracking.ball} tracks={tracking.tracks} lang={lang} onJump={jumpToAction} />}
        {tracking && structured?.formation_analysis && <FormationReads analysis={structured.formation_analysis} trajectories={tracking.trajectories}
          tracks={tracking.tracks} lang={lang} onJump={jumpToAction} onLoop={w => {
            setSelectedTrackId(null);
            seekTo(w.start_time, w.players.map(p => p.track_id));
            setLoopAB({ enabled: true, a: w.start_time, b: Math.min(w.end_time, duration) });
            videoRef.current?.play().catch(() => setIsPlaying(false));
          }} />}
        {tracking && activePoss && <LocalMatchups reads={structured?.local_matchups ?? []}
          tracks={tracking.tracks} lang={lang} onJump={jumpToAction} onLoop={(read, ids) => {
            const a = Math.max(activePoss.start_time, read.start - .8);
            const b = Math.min(activePoss.end_time, duration, read.end + .8);
            if (a >= b) return;
            setSelectedTrackId(null);
            seekTo(a, ids);
            setLoopAB({ enabled: true, a, b });
            videoRef.current?.play().catch(() => setIsPlaying(false));
          }} />}
        {tracking && <ScreenReads diagnostics={structured?.screen_diagnostics} reads={structured?.screen_reads ?? []} tracks={tracking.tracks} lang={lang} onJump={jumpToAction} />}
        {tracking && <PlayBreakdowns tracking={tracking} lang={lang} onJump={jumpToAction}
          onLoop={play => {
            setSelectedTrackId(null);
            seekTo(play.start_time);
            setLoopAB({ enabled: true, a: play.start_time, b: Math.min(play.end_time, duration) });
            videoRef.current?.play().catch(() => setIsPlaying(false));
          }}
        />}
      </div>

      {/* 3-COLUMN ANALYTICAL WORKSPACE: Possessions+Tracks | Offense+Roles | Defense */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
        {/* COL 1 (4 cols): Possessions & Player Track Identity Inspector */}
        <div className="flex flex-col gap-3 lg:col-span-4">
          {/* Possessions List */}
          <div className="rounded-xl border border-slate-800 bg-[#111827] p-3">
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-300">{t(lang, 'possessions')} ({possessions.length})</h3>
              <div className="flex items-center gap-1">
                <button onClick={handleAddPossession} className="flex items-center gap-1 rounded bg-slate-800 px-2 py-1 text-[11px] text-slate-200 hover:bg-slate-700">
                  <Plus className="h-3 w-3" /> 新建
                </button>
                <button onClick={handleSplitPossession} className="flex items-center gap-1 rounded bg-slate-800 px-2 py-1 text-[11px] text-slate-200 hover:bg-slate-700" title="在当前时间点拆分回合">
                  <Scissors className="h-3 w-3" /> 拆分
                </button>
              </div>
            </div>
            <div className="max-h-44 space-y-1 overflow-y-auto text-xs">
              {possessions.map((p) => (
                <div
                  key={p.id}
                  onClick={() => setActivePossId(p.id)}
                  className={`flex cursor-pointer items-center justify-between rounded-lg border px-2.5 py-1.5 ${
                    p.id === activePoss?.id ? 'border-blue-500 bg-blue-950/40 text-white' : 'border-slate-800 bg-slate-900/60 text-slate-300 hover:border-slate-700'
                  }`}
                >
                  <div>
                    <span className="font-mono font-bold">{p.code}</span>
                    <span className="ml-2 font-mono text-[11px] text-slate-400">
                      {p.start_time.toFixed(1)}s–{p.end_time.toFixed(1)}s
                    </span>
                    {p.is_replay && <span className="ml-1.5 rounded bg-amber-500/20 px-1 text-[10px] text-amber-300">REPLAY</span>}
                  </div>
                  <div className="flex items-center gap-1">
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        handleToggleReplay(p);
                      }}
                      className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300 hover:bg-slate-700"
                    >
                      {p.is_replay ? '取消回放' : '标回放'}
                    </button>
                    {possessions.length > 1 && (
                      <button
                        onClick={async (e) => {
                          e.stopPropagation();
                          await api.deletePossession(p.id);
                          await loadVideoDetail();
                        }}
                        className="p-0.5 text-slate-500 hover:text-rose-400"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Player Track List & Identity Binding (No Re-detection!) */}
          <div className="rounded-xl border border-slate-800 bg-[#111827] p-3">
            <div className="mb-2 flex items-center justify-between">
              <h3 className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-slate-300">
                <Users className="h-3.5 w-3.5 text-blue-400" /> 追踪球员与身份绑定 ({tracking?.tracks.length ?? 0})
              </h3>
            </div>
            <div className="max-h-40 space-y-1 overflow-y-auto text-xs">
              {(tracking?.tracks || []).map((tr) => (
                <div
                  key={tr.track_id}
                  onClick={() => setSelectedTrackId(tr.track_id)}
                  className={`flex cursor-pointer items-center justify-between rounded-md border px-2 py-1 ${
                    tr.track_id === selectedTrackId ? 'border-cyan-400 bg-cyan-950/35 text-white' : 'border-slate-800 bg-slate-900/50 text-slate-300 hover:border-slate-700'
                  }`}
                >
                  <div className="flex items-center gap-2">
                    <span
                      className="inline-flex h-5 w-5 items-center justify-center rounded-full text-[10px] font-bold text-white"
                      style={{ backgroundColor: tr.team_color_hex || (tr.team_side === 'offense' ? '#2563eb' : tr.team_side === 'defense' ? '#dc2626' : '#64748b') }}
                    >
                      {tr.jersey_number || tr.track_num}
                    </span>
                    <span className="font-medium">{tr.display_name}</span>
                    <span className="text-[10px] text-slate-400">({lang === 'zh' ? { offense: '进攻', defense: '防守', unknown: '攻防未知', referee: '裁判' }[tr.team_side] : tr.team_side})</span>
                  </div>
                  <IdentityStatus lang={lang} track={tr} />
                </div>
              ))}
            </div>

            {/* Selected Player Quick Editor + Track Merge/Split/Swap */}
            {selectedTrack && selectedTrack.track_num > 0 && (
              <div className="mt-3 space-y-2 rounded-lg border border-cyan-500/30 bg-slate-950/80 p-2.5 text-xs">
                <div className="flex items-center justify-between font-semibold text-cyan-300">
                  <span>编辑球员身份（直接更新，不重跑检测）</span>
                  <button
                    onClick={async () => {
                      await api.deleteTrack(selectedTrack.track_id);
                      setSelectedTrackId(null);
                      if (activePoss) await loadPossessionData(activePoss.id);
                    }}
                    className="text-rose-400 hover:underline"
                  >
                    删除误检
                  </button>
                </div>
                <JerseyEvidence lang={lang} track={selectedTrack} />
                <div className="grid grid-cols-2 gap-2">
                  <input value={editName} onChange={(e) => setEditName(e.target.value)} placeholder="真实姓名" className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-white" />
                  <input value={editJersey} onChange={(e) => setEditJersey(e.target.value)} placeholder="号码 #15" className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-white" />
                  <select value={editSide} onChange={(e) => setEditSide(e.target.value as any)} className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-white">
                    <option value="offense">进攻方 (Offense)</option>
                    <option value="defense">防守方 (Defense)</option>
                    <option value="referee">裁判 (Referee)</option>
                    <option value="unknown">未分类</option>
                  </select>
                  <div className="flex items-center gap-2">
                    <input type="color" value={editColor} onChange={(e) => setEditColor(e.target.value)} className="h-7 w-10 rounded border border-slate-700 bg-transparent" />
                    <button onClick={handleSaveIdentity} className="flex-1 rounded bg-cyan-600 px-2 py-1 font-semibold text-white hover:bg-cyan-500">
                      保存身份
                    </button>
                  </div>
                </div>
                {/* Roster quick pick */}
                {videoDetail?.roster?.length > 0 && (
                  <select
                    defaultValue=""
                    onChange={(e) => {
                      const pl = videoDetail.roster.find((r: any) => r.player_id === e.target.value);
                      if (pl) {
                        setEditName(pl.full_name);
                        setEditJersey(pl.jersey_number || '');
                      }
                    }}
                    className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-300"
                  >
                    <option value="">从比赛名单快速选择球员...</option>
                    {videoDetail.roster.map((r: any) => (
                      <option key={r.roster_id} value={r.player_id}>
                        #{r.jersey_number || '?'} {r.full_name} ({r.position || '-'})
                      </option>
                    ))}
                  </select>
                )}
                {/* Track Merge / Split / Swap ID Switch Repair */}
                <div className="flex flex-wrap items-center gap-1.5 border-t border-slate-800 pt-2">
                  <button
                    onClick={async () => {
                      await api.splitTrack(selectedTrack.track_id, currentTime);
                      if (activePoss) await loadPossessionData(activePoss.id);
                    }}
                    className="rounded bg-slate-800 px-2 py-0.5 text-[10px] text-slate-200 hover:bg-slate-700"
                  >
                    在 t={currentTime.toFixed(1)}s 拆分轨迹
                  </button>
                  <select value={mergeTargetId} onChange={(e) => setMergeTargetId(e.target.value)} className="rounded bg-slate-900 px-1.5 py-0.5 text-[10px] text-slate-300">
                    <option value="">合并到轨迹...</option>
                    {(tracking?.tracks || []).filter((x) => x.track_num > 0 && x.track_id !== selectedTrack.track_id).map((x) => (
                      <option key={x.track_id} value={x.track_id}>{x.display_name}</option>
                    ))}
                  </select>
                  {mergeTargetId && (
                    <button
                      onClick={async () => {
                        await api.mergeTracks(selectedTrack.track_id, mergeTargetId);
                        setMergeTargetId('');
                        setSelectedTrackId(mergeTargetId);
                        if (activePoss) await loadPossessionData(activePoss.id);
                      }}
                      className="rounded bg-amber-600 px-2 py-0.5 text-[10px] text-white"
                    >
                      确认合并
                    </button>
                  )}
                  <select value={swapTargetId} onChange={(e) => setSwapTargetId(e.target.value)} className="rounded bg-slate-900 px-1.5 py-0.5 text-[10px] text-slate-300">
                    <option value="">修复 ID 交换...</option>
                    {(tracking?.tracks || []).filter((x) => x.track_num > 0 && x.track_id !== selectedTrack.track_id).map((x) => (
                      <option key={x.track_id} value={x.track_id}>{x.display_name}</option>
                    ))}
                  </select>
                  {swapTargetId && (
                    <button
                      onClick={async () => {
                        await api.swapTracks(selectedTrack.track_id, swapTargetId, currentTime);
                        setSwapTargetId('');
                        if (activePoss) await loadPossessionData(activePoss.id);
                      }}
                      className="rounded bg-purple-600 px-2 py-0.5 text-[10px] text-white"
                    >
                      从当前帧交换
                    </button>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>

        {/* COL 2 (4 cols): Offensive Tactical Analysis & Player Roles */}
        <div className="flex flex-col gap-3 rounded-xl border border-slate-800 bg-[#111827] p-3 lg:col-span-4">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-bold uppercase tracking-wider text-blue-300">{t(lang, 'offensive_tactics')}</h3>
            <span className="text-[10px] text-slate-400">点击条目联动跳转</span>
          </div>

          {!structured ? (
            <div className="py-6 text-center text-xs text-slate-500">尚未生成战术分析，请点击上方「规则战术分析」或「检测与追踪」。</div>
          ) : (
            <div className="space-y-2.5 text-xs">
              <div
                onClick={() => structured.offense.alignment.start_time != null && seekTo(structured.offense.alignment.start_time)}
                className="cursor-pointer rounded-lg border border-slate-800 bg-slate-900/70 p-2.5 hover:border-blue-500/60"
              >
                <div className="flex justify-between">
                  <span className="text-slate-400">Layer 1 初始阵型</span>
                  <span className="font-mono text-[10px] text-slate-400">score {structured.offense.alignment.confidence.toFixed(2)}</span>
                </div>
                <div className="mt-0.5 font-semibold text-white">{formatBilingualLabel(structured.offense.alignment.label)}</div>
                <p className="mt-1 text-[11px] text-slate-400">{structured.offense.alignment.evidence}</p>
              </div>

              <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5">
                <div className="flex justify-between">
                  <span className="text-slate-400">Layer 2 战术体系 {structured.offense.system.is_candidate && <span className="rounded bg-amber-500/20 px-1 text-[10px] text-amber-300">Candidate</span>}</span>
                  <span className="font-mono text-[10px] text-slate-400">score {structured.offense.system.confidence.toFixed(2)}</span>
                </div>
                <div className="mt-0.5 font-semibold text-white">{formatBilingualLabel(structured.offense.system.label)}</div>
                <p className="mt-1 text-[11px] text-slate-400">{structured.offense.system.evidence}</p>
              </div>

              <div>
                <div className="mb-1 text-[11px] font-semibold text-slate-400">Layer 3 具体进攻动作 ({structured.offense.actions.length})</div>
                <div className="max-h-36 space-y-1.5 overflow-y-auto">
                  {structured.offense.actions.length === 0 ? (
                    <div className="text-[11px] text-slate-500">未检测到高置信度进攻动作</div>
                  ) : (
                    structured.offense.actions.map((act, i) => (
                      <div
                        key={i}
                        onClick={() => seekTo(act.start_time, act.participants)}
                        className="cursor-pointer rounded border border-slate-800 bg-slate-900/70 p-2 hover:border-blue-500/60"
                      >
                        <div className="flex items-center justify-between">
                          <span className="font-semibold text-blue-200">{formatBilingualLabel(act.type)}</span>
                          <span className="font-mono text-[10px] text-cyan-300">{act.start_time.toFixed(1)}s–{act.end_time.toFixed(1)}s</span>
                        </div>
                        <p className="mt-0.5 text-[11px] text-slate-400">{act.evidence}</p>
                      </div>
                    ))
                  )}
                </div>
              </div>

              <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-2">
                <span className="text-slate-400">Layer 4 终结方式（软件推断，非官方 Synergy）: </span>
                <strong className="text-white">{formatBilingualLabel(structured.offense.finishing_play_type.label)}</strong>
                {structured.result.shot_type && (
                  <div className="mt-1 text-[11px] text-slate-300">
                    Layer 5 出手: {formatBilingualLabel(structured.result.shot_type)} · 区域: {structured.result.shot_zone || '—'}
                  </div>
                )}
              </div>

              {/* Player Tactical Roles */}
              <div>
                <div className="mb-1 text-[11px] font-semibold text-slate-400">{t(lang, 'player_roles')} ({structured.player_roles.length})</div>
                <div className="max-h-40 space-y-1 overflow-y-auto">
                  {structured.player_roles.map((pr, idx) => (
                    <div
                      key={idx}
                      onClick={() => {
                        seekTo(pr.start_time, pr.track_id ? [pr.track_id] : []);
                        if (pr.track_id) setSelectedTrackId(pr.track_id);
                      }}
                      className="cursor-pointer rounded border border-slate-800 bg-slate-900/60 px-2 py-1.5 hover:border-cyan-500/60"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-slate-100">{tracking?.tracks.find(tr => tr.track_id === pr.track_id)?.display_name ?? pr.player_name}</span>
                        <span className={`rounded px-1.5 py-0.5 text-[10px] ${pr.side === 'offense' ? 'bg-blue-500/20 text-blue-300' : 'bg-rose-500/20 text-rose-300'}`}>
                          {pr.roles.map((r) => formatBilingualLabel(r)).join(' / ')}
                        </span>
                      </div>
                      <div className="mt-0.5 text-[10px] text-slate-400">{pr.evidence}</div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>

        {/* COL 3 (4 cols): Defensive Tactical Analysis */}
        <div className="flex flex-col gap-3 rounded-xl border border-slate-800 bg-[#111827] p-3 lg:col-span-4">
          <div className="flex items-center justify-between">
            <h3 className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-rose-300">
              <Shield className="h-3.5 w-3.5" /> {t(lang, 'defensive_tactics')}
            </h3>
            <span className="text-[10px] text-slate-400">多帧轨迹验证</span>
          </div>

          {!structured ? (
            <div className="py-6 text-center text-xs text-slate-500">暂无防守战术结果</div>
          ) : (
            <div className="space-y-2.5 text-xs">
              <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5">
                <div className="flex justify-between">
                  <span className="text-slate-400">Layer 1 基础防守体系</span>
                  <span className="font-mono text-[10px] text-slate-400">score {structured.defense.base_defense.confidence.toFixed(2)}</span>
                </div>
                <div className="mt-0.5 font-semibold text-white">{formatBilingualLabel(structured.defense.base_defense.label)}</div>
                {structured.defense.formation?.label && (
                  <div className="mt-0.5 text-amber-300">Layer 2 阵型: {formatBilingualLabel(structured.defense.formation.label)}</div>
                )}
                <p className="mt-1 text-[11px] text-slate-400">{structured.defense.base_defense.evidence}</p>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div
                  onClick={() => structured.defense.screen_navigation?.start_time != null && seekTo(structured.defense.screen_navigation.start_time)}
                  className="cursor-pointer rounded-lg border border-slate-800 bg-slate-900/70 p-2 hover:border-rose-500/50"
                >
                  <div className="text-[10px] text-slate-400">Layer 3A 绕掩护方式</div>
                  <div className="mt-0.5 font-semibold text-white">{formatBilingualLabel(structured.defense.screen_navigation?.label)}</div>
                  <div className="mt-0.5 text-[10px] text-slate-400">{structured.defense.screen_navigation?.evidence || '—'}</div>
                </div>
                <div
                  onClick={() => structured.defense.screen_coverage?.start_time != null && seekTo(structured.defense.screen_coverage.start_time)}
                  className="cursor-pointer rounded-lg border border-slate-800 bg-slate-900/70 p-2 hover:border-rose-500/50"
                >
                  <div className="text-[10px] text-slate-400">Layer 3B 挡拆策略</div>
                  <div className="mt-0.5 font-semibold text-white">{formatBilingualLabel(structured.defense.screen_coverage?.label)}</div>
                  <div className="mt-0.5 text-[10px] text-slate-400">{structured.defense.screen_coverage?.evidence || '—'}</div>
                </div>
              </div>

              <div>
                <div className="mb-1 text-[11px] font-semibold text-slate-400">Layer 4 协防与轮转</div>
                <div className="space-y-1">
                  {(structured.defense.help_defense || []).map((hd, i) => (
                    <div
                      key={i}
                      onClick={() => hd.start_time != null && seekTo(hd.start_time, hd.participants)}
                      className="cursor-pointer rounded border border-slate-800 bg-slate-900/60 p-2 hover:border-rose-500/50"
                    >
                      <div className="flex justify-between font-medium text-slate-100">
                        <span>{formatBilingualLabel(hd.label)}</span>
                        {hd.start_time != null && <span className="font-mono text-[10px] text-cyan-300">{hd.start_time.toFixed(1)}s</span>}
                      </div>
                      <p className="mt-0.5 text-[11px] text-slate-400">{hd.evidence}</p>
                    </div>
                  ))}
                </div>
              </div>

              <div>
                <div className="mb-1 text-[11px] font-semibold text-slate-400">Layer 5 防守失误评估（禁止仅按进球倒推）</div>
                <div className="space-y-1">
                  {(structured.defense.breakdown || []).map((bd, i) => (
                    <div
                      key={i}
                      onClick={() => bd.start_time != null && seekTo(bd.start_time, bd.participants)}
                      className="cursor-pointer rounded border border-slate-800 bg-slate-900/60 p-2 hover:border-rose-500/50"
                    >
                      <div className="font-medium text-amber-200">{formatBilingualLabel(bd.label)}</div>
                      <p className="mt-0.5 text-[11px] text-slate-400">{bd.evidence}</p>
                    </div>
                  ))}
                </div>
              </div>

              {/* Quality & Missing Evidence */}
              {structured.quality.missing_evidence.length > 0 && (
                <div className="rounded-lg border border-amber-500/30 bg-amber-950/25 p-2 text-[11px] text-amber-200">
                  <div className="mb-1 flex items-center gap-1 font-semibold">
                    <AlertTriangle className="h-3.5 w-3.5" /> 缺失证据 / 数据质量提示
                  </div>
                  <ul className="list-disc pl-4">
                    {structured.quality.missing_evidence.map((m, i) => <li key={i}>{m}</li>)}
                  </ul>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* BOTTOM PANEL: Local Event-Graph Coach Commentary + Local ML + Human-in-the-Loop Review */}
      <div className="grid grid-cols-1 gap-3 rounded-xl border border-slate-800 bg-[#111827] p-4 lg:grid-cols-12">
        <div className="space-y-2.5 text-xs lg:col-span-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="font-bold uppercase tracking-wider text-emerald-300">
              本地事件图谱战报 & 教练解读（零 LLM 离线运行）
            </h3>
            <span className="font-mono text-[10px] text-slate-400">
              {tacticsResp?.active ? `v${tacticsResp.active.version} (${tacticsResp.active.source})` : '未分析'}
              {' · '}
              {tacticsResp?.local_ml_status?.trained_model
                ? `本地ML: ${tacticsResp.local_ml_status.trained_model.version}`
                : `本地ML样本: ${tacticsResp?.local_ml_status?.reviewed_possessions_count ?? 0}/${tacticsResp?.local_ml_status?.min_samples_per_target ?? 8}`}
            </span>
          </div>

          <p className="rounded-lg border border-slate-800 bg-slate-900/80 p-3 leading-relaxed text-slate-100">
            {structured?.analysis?.summary_zh || '请先完成球场标定与追踪，再点击「本地战术解读 ($0)」。'}
          </p>

          {/* Clickable Timestamped Event-Chain Coach Narrative */}
          {structured?.analysis?.event_narrative && structured.analysis.event_narrative.length > 0 && (
            <div className="space-y-1 rounded-lg border border-slate-800/80 bg-slate-950/70 p-2.5">
              <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-cyan-300">
                分步事件链复盘（点击任意步骤联动跳转视频与 2D 战术板）
              </div>
              {structured.analysis.event_narrative.map((step, i) => (
                <div
                  key={i}
                  onClick={() => seekTo(step.time, step.participants)}
                  className="cursor-pointer rounded border border-transparent px-2 py-1 text-[11px] leading-snug text-slate-200 hover:border-cyan-500/40 hover:bg-slate-900"
                >
                  {lang === 'zh' ? step.zh : step.en}
                </div>
              ))}
            </div>
          )}

          {/* Key Advantage + Targeted Coaching Adjustment */}
          {structured?.analysis?.key_advantage && (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div className="rounded-lg border border-blue-500/25 bg-blue-950/20 p-2.5">
                <div className="mb-0.5 text-[10px] font-semibold text-blue-300">关键优势来源</div>
                <p className="text-[11px] leading-relaxed text-slate-200">{structured.analysis.key_advantage}</p>
              </div>
              <div className="rounded-lg border border-emerald-500/25 bg-emerald-950/20 p-2.5">
                <div className="mb-0.5 text-[10px] font-semibold text-emerald-300">攻防针对性调整建议</div>
                <p className="text-[11px] leading-relaxed text-slate-200">{structured.analysis.possible_adjustment}</p>
              </div>
            </div>
          )}

          {/* Interpretable Spatiotemporal Metrics & Local ML Output */}
          {structured?.analysis?.spatiotemporal_features && (
            <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-2.5 py-2 font-mono text-[10px] text-slate-300">
              <span>空间凸包: <strong className="text-cyan-300">{structured.analysis.spatiotemporal_features.init_spacing_hull_sqft?.toFixed(0)} ft²</strong></span>
              <span>· 对位稳定度: <strong className="text-cyan-300">{Math.round((structured.analysis.spatiotemporal_features.def_matchup_stability_mean || 0) * 100)}%</strong></span>
              <span>· 最大攻筐推进: <strong className="text-cyan-300">{structured.analysis.spatiotemporal_features.off_max_rim_approach_ft?.toFixed(1)} ft</strong></span>
              <span>· 协防收缩: <strong className="text-cyan-300">{structured.analysis.spatiotemporal_features.def_max_paint_collapse_ft?.toFixed(1)} ft</strong></span>
              <span>· 挡拆纵深差: <strong className="text-cyan-300">{structured.analysis.spatiotemporal_features.screen_def_depth_bias_ft?.toFixed(1)} ft</strong></span>
            </div>
          )}

          {structured?.analysis?.local_ml?.predictions && (
            <div className="rounded-lg border border-indigo-500/30 bg-indigo-950/25 p-2 text-[11px] text-indigo-200">
              <span className="font-semibold">本地自训练 ML 模型融合输出 ({structured.analysis.local_ml.model_version}): </span>
              {Object.entries(structured.analysis.local_ml.predictions).map(([k, v]) => (
                <span key={k} className="mr-2 inline-block font-mono">
                  {k}=<strong>{v.label}</strong> ({(v.probability * 100).toFixed(0)}%{v.calibrated ? ' 已校准' : ''})
                </span>
              ))}
            </div>
          )}

          <div className="text-[11px] text-amber-300/90">
            {structured?.quality?.confidence_calibrated
              ? '本地 ML 概率已完成 Platt/Sigmoid 校准。'
              : t(lang, 'uncalibrated_note')}
          </div>
        </div>

        {/* Human Review Form */}
        <div className="space-y-2 rounded-lg border border-slate-800 bg-slate-950/70 p-3 text-xs lg:col-span-6">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5 font-semibold text-emerald-300">
              <CheckCircle2 className="h-4 w-4" /> 人工审核与修正 (Human-in-the-Loop)
            </span>
            <select
              value={revStatus}
              onChange={(e) => setRevStatus(e.target.value as any)}
              className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
            >
              <option value="confirmed">确认正确 (Confirmed)</option>
              <option value="corrected">人工修正 (Corrected)</option>
              <option value="indeterminate">无法判断 (Indeterminate)</option>
              <option value="unreviewed">待审核 (Unreviewed)</option>
            </select>
          </div>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            <div>
              <label className="text-[10px] text-slate-400">进攻阵型</label>
              <select value={revAlign} onChange={(e) => setRevAlign(e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100">
                {(taxonomy?.taxonomy?.offense?.layer1_alignment || [{ id: 'Unknown' }]).map((x: any) => (
                  <option key={x.id} value={x.id}>{x.id}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="text-[10px] text-slate-400">进攻体系</label>
              <select value={revSystem} onChange={(e) => setRevSystem(e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100">
                {(taxonomy?.taxonomy?.offense?.layer2_system || [{ id: 'Unknown' }]).map((x: any) => (
                  <option key={x.id} value={x.id}>{x.id}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="text-[10px] text-slate-400">终结方式</label>
              <select value={revFinish} onChange={(e) => setRevFinish(e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100">
                {(taxonomy?.taxonomy?.offense?.layer4_finishing_play_type || [{ id: 'Unknown' }]).map((x: any) => (
                  <option key={x.id} value={x.id}>{x.id}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="text-[10px] text-slate-400">基础防守</label>
              <select value={revBaseDef} onChange={(e) => setRevBaseDef(e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100">
                {(taxonomy?.taxonomy?.defense?.layer1_base_defense || [{ id: 'Unknown' }]).map((x: any) => (
                  <option key={x.id} value={x.id}>{x.id}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="text-[10px] text-slate-400">挡拆防守</label>
              <select value={revCov} onChange={(e) => setRevCov(e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100">
                <option value="">(无/未发生)</option>
                {(taxonomy?.taxonomy?.defense?.layer3_screen_coverage || []).map((x: any) => (
                  <option key={x.id} value={x.id}>{x.id}</option>
                ))}
              </select>
            </div>
            <div className="grid grid-cols-2 gap-1">
              <div>
                <label className="text-[10px] text-slate-400">得分</label>
                <input type="number" min={0} max={4} value={revPoints} onChange={(e) => setRevPoints(e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-white" />
              </div>
              <div>
                <label className="text-[10px] text-slate-400">完整回合</label>
                <select value={revComplete} onChange={(e) => setRevComplete(e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-1 py-1 text-white">
                  <option value="null">未知</option>
                  <option value="true">完整</option>
                  <option value="false">不完整</option>
                </select>
              </div>
            </div>
          </div>
          <div className="flex gap-2">
            <input value={revNotes} onChange={(e) => setRevNotes(e.target.value)} placeholder="人工战术备注 / 教练点评..." className="flex-1 rounded border border-slate-700 bg-slate-900 px-2.5 py-1 text-white" />
            <button disabled={!tacticsResp || contextBusy} onClick={handleSaveReview} className="disabled:opacity-50 rounded-md bg-emerald-600 px-4 py-1 font-semibold text-white hover:bg-emerald-500">
              保存审核版本
            </button>
          </div>
        </div>
      </div>

      {/* Court Calibration Modal */}
      {showCalModal && videoId && (
        <CalibrationModal
          videoId={videoId}
          possessionId={activePoss?.id || null}
          timestamp={currentTime}
          courtStandard={videoDetail?.game?.court_standard || 'NBA'}
          onClose={() => setShowCalModal(false)}
          onSaved={() => {
            if (activePoss?.id) loadPossessionData(activePoss.id);
          }}
        />
      )}
    </div>
  );
};
