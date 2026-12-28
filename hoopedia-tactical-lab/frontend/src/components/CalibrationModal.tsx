import React, { useEffect, useRef, useState } from 'react';
import { CheckCircle2, Crosshair, RotateCcw, Sparkles, Trash2, X } from 'lucide-react';
import { api } from '../api';
import type { CourtLandmark } from '../types';

interface Pair {
  landmark_id: string;
  label: string;
  image_x: number;
  image_y: number;
  court_x: number;
  court_y: number;
}

interface Props {
  videoId: string;
  possessionId: string | null;
  timestamp: number;
  courtStandard?: 'NBA' | 'FIBA';
  onClose: () => void;
  onSaved: () => void;
}

export const CalibrationModal: React.FC<Props> = ({
  videoId,
  possessionId,
  timestamp,
  courtStandard = 'NBA',
  onClose,
  onSaved,
}) => {
  const [landmarks, setLandmarks] = useState<CourtLandmark[]>([]);
  const [pairs, setPairs] = useState<Pair[]>([]);
  const [pendingLandmark, setPendingLandmark] = useState<CourtLandmark | null>(null);
  const [imgNatural, setImgNatural] = useState({ w: 1280, h: 720 });
  const [wireframe, setWireframe] = useState<number[][][]>([]);
  const [reprojErr, setReprojErr] = useState<{ px: number; ft: number; conf: number; valid: boolean } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [autoMsg, setAutoMsg] = useState<string | null>(null);
  const [draggingIdx, setDraggingIdx] = useState<number | null>(null);
  const imgBoxRef = useRef<HTMLDivElement | null>(null);

  const frameUrl = `/api/videos/${videoId}/frame?t=${timestamp.toFixed(3)}`;

  useEffect(() => {
    api.getLandmarks(courtStandard).then((res) => {
      setLandmarks(res.landmarks);
      // Pre-select first canonical landmark to streamline 4-point clicking
      if (res.landmarks.length > 0) setPendingLandmark(res.landmarks[0]);
    });
    api.listCalibrations(videoId, possessionId || undefined).then((cals) => {
      const manual = cals.find((c) => c.method === 'manual' && c.image_points_json?.length >= 4);
      if (manual) {
        const loaded: Pair[] = manual.image_points_json.map((ip: number[], i: number) => ({
          landmark_id: manual.landmark_ids_json?.[i] || `pt_${i}`,
          label: manual.landmark_ids_json?.[i] || `#${i + 1}`,
          image_x: ip[0],
          image_y: ip[1],
          court_x: manual.court_points_json[i][0],
          court_y: manual.court_points_json[i][1],
        }));
        setPairs(loaded);
        if (manual.wireframe_image_polylines) setWireframe(manual.wireframe_image_polylines);
        setReprojErr({
          px: manual.reprojection_error_px ?? 0,
          ft: manual.reprojection_error_ft ?? 0,
          conf: manual.confidence ?? 0,
          valid: manual.is_valid,
        });
      }
    });
  }, [videoId, possessionId, courtStandard]);

  // Live Homography preview whenever >= 4 points exist
  useEffect(() => {
    if (pairs.length < 4) {
      setWireframe([]);
      setReprojErr(null);
      return;
    }
    const timer = setTimeout(() => {
      api
        .previewCalibration({
          video_id: videoId,
          possession_id: possessionId,
          timestamp,
          court_standard: courtStandard,
          points: pairs.map((p) => ({
            landmark_id: p.landmark_id,
            image_x: p.image_x,
            image_y: p.image_y,
            court_x: p.court_x,
            court_y: p.court_y,
          })),
        })
        .then((res) => {
          setError(null);
          setWireframe(res.wireframe_image_polylines || []);
          setReprojErr({
            px: res.reprojection_error_px,
            ft: res.reprojection_error_ft,
            conf: res.confidence,
            valid: res.is_valid,
          });
        })
        .catch((err: Error) => {
          setError(err.message);
          setWireframe([]);
          setReprojErr(null);
        });
    }, 120);
    return () => clearTimeout(timer);
  }, [pairs, videoId, possessionId, timestamp, courtStandard]);

  const toImageCoords = (e: React.MouseEvent<HTMLDivElement>): [number, number] => {
    const rect = e.currentTarget.getBoundingClientRect();
    const rx = (e.clientX - rect.left) / rect.width;
    const ry = (e.clientY - rect.top) / rect.height;
    return [
      Math.max(0, Math.min(imgNatural.w, rx * imgNatural.w)),
      Math.max(0, Math.min(imgNatural.h, ry * imgNatural.h)),
    ];
  };

  const handleVideoClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (draggingIdx !== null) return;
    if (!pendingLandmark) {
      setError('请先在右侧标准球场上点击选择一个目标关键点。');
      return;
    }
    const [ix, iy] = toImageCoords(e);
    setPairs((prev) => [
      ...prev.filter((p) => p.landmark_id !== pendingLandmark.id),
      {
        landmark_id: pendingLandmark.id,
        label: pendingLandmark.label_zh,
        image_x: Math.round(ix * 10) / 10,
        image_y: Math.round(iy * 10) / 10,
        court_x: pendingLandmark.x,
        court_y: pendingLandmark.y,
      },
    ]);
    setError(null);
    // Advance to next unselected landmark for fast workflow
    const usedIds = new Set([...pairs.map((p) => p.landmark_id), pendingLandmark.id]);
    const next = landmarks.find((l) => !usedIds.has(l.id));
    setPendingLandmark(next || null);
  };

  const handleVideoMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (draggingIdx === null) return;
    const [ix, iy] = toImageCoords(e);
    setPairs((prev) =>
      prev.map((p, idx) => (idx === draggingIdx ? { ...p, image_x: Math.round(ix * 10) / 10, image_y: Math.round(iy * 10) / 10 } : p))
    );
  };

  const handleAutoCalibrate = async () => {
    setAutoMsg('正在尝试自动检测球场线条与边界...');
    try {
      const res = await api.autoCalibrate(videoId, timestamp, possessionId || undefined);
      if (res.success) {
        setAutoMsg(`自动标定成功（置信度 ${(res.calibration.confidence * 100).toFixed(0)}%，建议核对反投影线条或微调）`);
        setWireframe(res.wireframe_image_polylines || []);
        onSaved();
      } else {
        setAutoMsg(res.message);
      }
    } catch (err: any) {
      setAutoMsg(err.message);
    }
  };

  const handleSave = async () => {
    if (pairs.length < 4) {
      setError('至少需要 4 组不共线的地面关键点对应关系。');
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await api.saveCalibration({
        video_id: videoId,
        possession_id: possessionId,
        timestamp,
        court_standard: courtStandard,
        points: pairs.map((p) => ({
          landmark_id: p.landmark_id,
          image_x: p.image_x,
          image_y: p.image_y,
          court_x: p.court_x,
          court_y: p.court_y,
        })),
        reproject_downstream: true,
      });
      onSaved();
      onClose();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm">
      <div className="flex max-h-[94vh] w-full max-w-6xl flex-col overflow-hidden rounded-xl border border-slate-700 bg-[#0d1424] shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3">
          <div>
            <h2 className="flex items-center gap-2 text-base font-semibold text-white">
              <Crosshair className="h-4 w-4 text-blue-400" />
              球场 Homography 手动 / 自动标定 (t = {timestamp.toFixed(2)}s · {courtStandard} 94×50ft)
            </h2>
            <p className="text-xs text-slate-400">
              步骤：1) 在右侧二维球场选择地标点 → 2) 在左侧真实视频中点击对应地面位置（可拖动微调）→ 至少选 4 组不共线点即实时反投影标准球场线条。
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={handleAutoCalibrate}
              className="flex items-center gap-1.5 rounded-md border border-indigo-500/40 bg-indigo-500/15 px-3 py-1.5 text-xs font-medium text-indigo-300 hover:bg-indigo-500/25"
            >
              <Sparkles className="h-3.5 w-3.5" /> 尝试自动标定
            </button>
            <button onClick={onClose} className="rounded-md p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white">
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Main Split Calibration Area */}
        <div className="grid flex-1 grid-cols-1 gap-4 overflow-y-auto p-4 lg:grid-cols-2">
          {/* LEFT: Video Frame + Live Wireframe Back-projection */}
          <div className="flex flex-col gap-2">
            <div className="flex items-center justify-between text-xs text-slate-300">
              <span className="font-medium">左侧：真实视频画面（点击标注 / 拖动调整）</span>
              {pendingLandmark && (
                <span className="rounded bg-blue-500/20 px-2 py-0.5 text-blue-300">
                  当前待点选：{pendingLandmark.label_zh}
                </span>
              )}
            </div>
            <div
              ref={imgBoxRef}
              onClick={handleVideoClick}
              onMouseMove={handleVideoMouseMove}
              onMouseUp={() => setDraggingIdx(null)}
              className="relative cursor-crosshair overflow-hidden rounded-lg border border-slate-700 bg-black"
            >
              <img
                src={frameUrl}
                alt="Video Frame"
                className="block w-full select-none"
                draggable={false}
                onLoad={(e) => setImgNatural({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })}
              />
              {/* Back-projected NBA court wireframe SVG */}
              <svg
                viewBox={`0 0 ${imgNatural.w} ${imgNatural.h}`}
                className="pointer-events-none absolute inset-0 h-full w-full"
              >
                {wireframe.map((poly, pi) => (
                  <polyline
                    key={pi}
                    points={poly.map(([x, y]) => `${x},${y}`).join(' ')}
                    fill="none"
                    stroke="#22d3ee"
                    strokeWidth={Math.max(2, imgNatural.w / 450)}
                    strokeOpacity="0.82"
                  />
                ))}
              </svg>
              {/* Draggable numbered point markers */}
              {pairs.map((p, idx) => (
                <div
                  key={p.landmark_id}
                  onMouseDown={(e) => {
                    e.stopPropagation();
                    setDraggingIdx(idx);
                  }}
                  style={{
                    left: `${(p.image_x / imgNatural.w) * 100}%`,
                    top: `${(p.image_y / imgNatural.h) * 100}%`,
                  }}
                  title={`${idx + 1}. ${p.label} (${p.image_x}, ${p.image_y})`}
                  className="absolute -translate-x-1/2 -translate-y-1/2 cursor-grab rounded-full border-2 border-white bg-amber-500 px-1.5 py-0.5 text-[10px] font-bold text-slate-950 shadow active:cursor-grabbing"
                >
                  {idx + 1}
                </div>
              ))}
            </div>
          </div>

          {/* RIGHT: Interactive Standard NBA 2D Court Landmarks */}
          <div className="flex flex-col gap-2">
            <div className="flex items-center justify-between text-xs text-slate-300">
              <span className="font-medium">右侧：标准二维球场关键点（点击选择目标地标）</span>
              <span className="text-slate-400">已配对：{pairs.length} / 至少 4 组</span>
            </div>
            <div className="relative overflow-hidden rounded-lg border border-slate-700 bg-[#121c30] p-2">
              <svg viewBox="-3 -3 100 56" className="w-full">
                {/* Court floor */}
                <rect x="0" y="0" width="94" height="50" fill="#17253e" stroke="#94a3b8" strokeWidth="0.5" />
                <line x1="47" y1="0" x2="47" y2="50" stroke="#94a3b8" strokeWidth="0.4" />
                <circle cx="47" cy="25" r="6" fill="none" stroke="#94a3b8" strokeWidth="0.4" />
                {/* Paints */}
                <rect x="0" y="17" width="19" height="16" fill="#1e3154" stroke="#94a3b8" strokeWidth="0.4" />
                <rect x="75" y="17" width="19" height="16" fill="#1e3154" stroke="#94a3b8" strokeWidth="0.4" />
                <circle cx="19" cy="25" r="6" fill="none" stroke="#94a3b8" strokeWidth="0.35" />
                <circle cx="75" cy="25" r="6" fill="none" stroke="#94a3b8" strokeWidth="0.35" />
                {/* 3PT lines */}
                <line x1="0" y1="3" x2="14" y2="3" stroke="#94a3b8" strokeWidth="0.35" />
                <line x1="0" y1="47" x2="14" y2="47" stroke="#94a3b8" strokeWidth="0.35" />
                <path d="M 14 3 A 23.75 23.75 0 0 1 14 47" fill="none" stroke="#94a3b8" strokeWidth="0.35" />
                <line x1="94" y1="3" x2="80" y2="3" stroke="#94a3b8" strokeWidth="0.35" />
                <line x1="94" y1="47" x2="80" y2="47" stroke="#94a3b8" strokeWidth="0.35" />
                <path d="M 80 3 A 23.75 23.75 0 0 0 80 47" fill="none" stroke="#94a3b8" strokeWidth="0.35" />

                {/* Selectable Landmarks */}
                {landmarks.map((lm) => {
                  const pairedIdx = pairs.findIndex((p) => p.landmark_id === lm.id);
                  const isPending = pendingLandmark?.id === lm.id;
                  return (
                    <g
                      key={lm.id}
                      onClick={() => setPendingLandmark(lm)}
                      className="cursor-pointer"
                    >
                      <circle
                        cx={lm.x}
                        cy={lm.y}
                        r={isPending ? 2.1 : pairedIdx >= 0 ? 1.8 : 1.3}
                        fill={pairedIdx >= 0 ? '#f59e0b' : isPending ? '#38bdf8' : '#475569'}
                        stroke="#ffffff"
                        strokeWidth={isPending ? 0.55 : 0.3}
                      />
                      {pairedIdx >= 0 && (
                        <text
                          x={lm.x}
                          y={lm.y + 0.6}
                          textAnchor="middle"
                          fontSize="2.1"
                          fontWeight="bold"
                          fill="#0f172a"
                        >
                          {pairedIdx + 1}
                        </text>
                      )}
                      <title>{`${lm.label_zh} (${lm.label_en}) [${lm.x}, ${lm.y}]`}</title>
                    </g>
                  );
                })}
              </svg>
            </div>

            {/* Paired Points List */}
            <div className="max-h-40 overflow-y-auto rounded-lg border border-slate-800 bg-slate-950/60 p-2 text-xs">
              {pairs.length === 0 ? (
                <p className="py-3 text-center text-slate-500">尚未添加关键点。请在右侧点选球场地标，再点击左侧视频画面。</p>
              ) : (
                <div className="space-y-1">
                  {pairs.map((p, idx) => (
                    <div key={p.landmark_id} className="flex items-center justify-between rounded bg-slate-900/90 px-2 py-1">
                      <span className="truncate text-slate-200">
                        <strong className="mr-1.5 text-amber-400">#{idx + 1}</strong>
                        {p.label}
                        <span className="ml-2 font-mono text-[10px] text-slate-400">
                          img({p.image_x.toFixed(0)},{p.image_y.toFixed(0)}) → ({p.court_x},{p.court_y})ft
                        </span>
                      </span>
                      <button
                        onClick={() => setPairs((prev) => prev.filter((_, i) => i !== idx))}
                        className="text-slate-500 hover:text-rose-400"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Footer Telemetry & Actions */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-800 bg-slate-950/70 px-5 py-3">
          <div className="flex flex-wrap items-center gap-3 text-xs">
            {reprojErr && (
              <span className={`flex items-center gap-1 rounded-full px-2.5 py-1 font-mono ${reprojErr.valid ? 'bg-emerald-500/15 text-emerald-300' : 'bg-rose-500/15 text-rose-300'}`}>
                <CheckCircle2 className="h-3.5 w-3.5" />
                重投影误差: {reprojErr.ft.toFixed(2)} ft ({reprojErr.px.toFixed(1)} px) · 评分 {(reprojErr.conf * 100).toFixed(0)}%
              </span>
            )}
            {autoMsg && <span className="text-indigo-300">{autoMsg}</span>}
            {error && <span className="text-rose-400">{error}</span>}
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() => setPairs([])}
              className="flex items-center gap-1 rounded-md border border-slate-700 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
            >
              <RotateCcw className="h-3.5 w-3.5" /> 清空重置
            </button>
            <button
              onClick={handleSave}
              disabled={pairs.length < 4 || saving}
              className="rounded-md bg-blue-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-40"
            >
              {saving ? '保存并重算二维坐标...' : '保存标定并更新二维战术板'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
