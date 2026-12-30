import React, { useState } from 'react';
import { AlertTriangle, Upload, X } from 'lucide-react';
import { api } from '../api';
import type { VideoItem } from '../types';

interface Props {
  onClose: () => void;
  onUploaded: (video: VideoItem, autoProcess: boolean) => void;
}

const DEFAULT_ROSTER_EXAMPLE = `[
  {"team": "home", "full_name": "Nikola Jokic", "jersey_number": "15", "position": "C", "is_starter": true},
  {"team": "home", "full_name": "Jamal Murray", "jersey_number": "27", "position": "PG", "is_starter": true},
  {"team": "home", "full_name": "Aaron Gordon", "jersey_number": "32", "position": "PF", "is_starter": true},
  {"team": "home", "full_name": "Michael Porter Jr.", "jersey_number": "1", "position": "SF", "is_starter": true},
  {"team": "home", "full_name": "Christian Braun", "jersey_number": "0", "position": "SG", "is_starter": true},
  {"team": "away", "full_name": "LeBron James", "jersey_number": "23", "position": "SF", "is_starter": true},
  {"team": "away", "full_name": "Anthony Davis", "jersey_number": "3", "position": "C", "is_starter": true},
  {"team": "away", "full_name": "Austin Reaves", "jersey_number": "15", "position": "SG", "is_starter": true},
  {"team": "away", "full_name": "Rui Hachimura", "jersey_number": "28", "position": "PF", "is_starter": true},
  {"team": "away", "full_name": "D'Angelo Russell", "jersey_number": "1", "position": "PG", "is_starter": true}
]`;

export const UploadVideoModal: React.FC<Props> = ({ onClose, onUploaded }) => {
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState('');
  const [sourceType, setSourceType] = useState('HIGHLIGHTS');
  const [mode, setMode] = useState('balanced');
  const [gameDate, setGameDate] = useState(new Date().toISOString().slice(0, 10));
  const [season, setSeason] = useState('2025-26');
  const [homeAbbr, setHomeAbbr] = useState('DEN');
  const [homeName, setHomeName] = useState('Denver Nuggets');
  const [useColors, setUseColors] = useState(false);
  const [homeColor, setHomeColor] = useState('#2563eb');
  const [awayAbbr, setAwayAbbr] = useState('LAL');
  const [awayName, setAwayName] = useState('Los Angeles Lakers');
  const [awayColor, setAwayColor] = useState('#dc2626');
  const [courtStandard, setCourtStandard] = useState('NBA');
  const [bundle, setBundle] = useState<File | null>(null);
  const [rosterText, setRosterText] = useState('');
  const [autoProcess, setAutoProcess] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file) {
      setError('请选择视频文件 (MP4 / MOV / MKV / WebM / AVI)');
      return;
    }
    setUploading(true);
    setError(null);
    try {
      const fd = new FormData();
      fd.append('file', file);
      fd.append('title', title || file.name.replace(/\.[^.]+$/, ''));
      fd.append('source_type', sourceType);
      fd.append('processing_mode', mode);
      fd.append('game_date', gameDate);
      fd.append('season', season);
      fd.append('home_team_abbr', homeAbbr);
      fd.append('home_team_name', homeName);
      if (useColors) fd.append('home_jersey_color', homeColor);
      fd.append('away_team_abbr', awayAbbr);
      fd.append('away_team_name', awayName);
      if (useColors) fd.append('away_jersey_color', awayColor);
      fd.append('court_standard', courtStandard);
      if (sourceType === 'HIGHLIGHTS' && autoProcess) fd.append('segment_highlights', 'true');
      if (bundle) fd.append('nba_bundle', bundle);
      else if (rosterText.trim()) fd.append('roster_json', rosterText.trim());
      const video = await api.uploadVideo(fd);
      onUploaded(video, autoProcess);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setUploading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm">
      <form
        onSubmit={handleSubmit}
        className="flex max-h-[92vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-slate-700 bg-[#0d1424] shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <h2 className="flex items-center gap-2 text-base font-semibold text-white">
            <Upload className="h-4 w-4 text-blue-400" /> 上传篮球比赛视频（本地存储处理）
          </h2>
          <button type="button" onClick={onClose} className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 overflow-y-auto p-5 text-xs">
          {/* File Drop */}
          <div>
            <label className="mb-1.5 block font-medium text-slate-300">视频文件 (MP4 / MOV / MKV / WebM / AVI)</label>
            <input
              type="file"
              accept=".mp4,.mov,.mkv,.webm,.avi,video/*"
              onChange={(e) => {
                const f = e.target.files?.[0] || null;
                setFile(f);
                if (f && !title) setTitle(f.name.replace(/\.[^.]+$/, ''));
              }}
              className="w-full rounded-lg border border-dashed border-slate-600 bg-slate-900/70 px-3 py-3 text-slate-200 file:mr-3 file:rounded file:border-0 file:bg-blue-600 file:px-3 file:py-1 file:text-xs file:text-white"
            />
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-slate-400">项目名称 / 比赛标题</label>
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="例如：DEN vs LAL Q4 Horns"
                className="w-full rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-100"
              />
            </div>
            <div>
              <label className="mb-1 block text-slate-400">视频来源类型（用于样本偏差隔离）</label>
              <select
                value={sourceType}
                onChange={(e) => setSourceType(e.target.value)}
                className="w-full rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-100"
              >
                <option value="HIGHLIGHTS">HIGHLIGHTS — 比赛集锦</option>
                <option value="SINGLE_POSSESSION">SINGLE_POSSESSION — 单个进攻回合</option>
                <option value="CONTINUOUS_PARTIAL_GAME">CONTINUOUS_PARTIAL_GAME — 连续局部比赛</option>
                <option value="FULL_GAME">FULL_GAME — 完整比赛录像</option>
                <option value="UNKNOWN">UNKNOWN — 未知来源</option>
              </select>
            </div>
          </div>

          {sourceType === 'HIGHLIGHTS' && (
            <div className="flex items-start gap-2 rounded-md border border-amber-500/30 bg-amber-950/30 p-2.5 text-amber-200">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
              <span>集锦视频存在选择偏差：系统仅统计集锦内战术出现次数与片段比例，不会将其混入球队真实赛季使用率或正式 PPP 效率统计。</span>
            </div>
          )}

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div>
              <label className="mb-1 block text-slate-400">处理模式</label>
              <select value={mode} onChange={(e) => setMode(e.target.value)} className="w-full rounded-md border border-slate-700 bg-slate-900 px-2 py-1.5 text-slate-100">
                <option value="fast">Fast 快速预览</option>
                <option value="balanced">Balanced 推荐默认</option>
                <option value="high">High Accuracy 高精度</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-slate-400">球场标准</label>
              <select disabled={!!bundle} value={courtStandard} onChange={(e) => setCourtStandard(e.target.value)} className="w-full rounded-md border border-slate-700 bg-slate-900 px-2 py-1.5 text-slate-100">
                <option value="NBA">NBA (94×50 ft)</option>
                <option value="FIBA">FIBA (28×15 m)</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-slate-400">比赛日期</label>
              <input type="date" value={gameDate} onChange={(e) => setGameDate(e.target.value)} className="w-full rounded-md border border-slate-700 bg-slate-900 px-2 py-1.5 text-slate-100" />
            </div>
            <div>
              <label className="mb-1 block text-slate-400">赛季</label>
              <input value={season} onChange={(e) => setSeason(e.target.value)} className="w-full rounded-md border border-slate-700 bg-slate-900 px-2 py-1.5 text-slate-100" />
            </div>
          </div>

          <label className="block space-y-1 text-slate-300">
            <span>可选 · Hoopedia 比赛数据包 JSON（逐回合记录和球员名单）</span>
            <input type="file" accept=".json" className="block w-full text-xs" onChange={async e => {
              const input = e.currentTarget;
              const next = input.files?.[0];
              setBundle(null);
              setError(null);
              if (!next) return;
              try {
                if (next.size > 4000000) throw new Error();
                const data = JSON.parse(await next.text());
                const box = data.box.boxScoreTraditional;
                if (!box.homeTeam?.teamTricode || !box.awayTeam?.teamTricode || box.gameId !== data.pbp.game.gameId) throw new Error();
                setCourtStandard('NBA');
                setHomeAbbr(box.homeTeam.teamTricode);
                setHomeName(box.homeTeam.teamName || box.homeTeam.teamTricode);
                setAwayAbbr(box.awayTeam.teamTricode);
                setAwayName(box.awayTeam.teamName || box.awayTeam.teamTricode);
                const day = box.gameCode?.slice(0, 8);
                if (/^\d{8}$/.test(day)) setGameDate(day.slice(0, 4) + '-' + day.slice(4, 6) + '-' + day.slice(6));
                setBundle(next);
              } catch {
                input.value = '';
                setError('请使用 Hoopedia 导出的同一场比赛的 JSON，最大 4 MB。');
              }
            }} />
            {bundle && <span className="block text-amber-300">已采用比赛名单，请核对赛季和日期。</span>}
          </label>

          <label className="flex items-center gap-2 text-slate-300">
            <input type="checkbox" checked={useColors} onChange={e => setUseColors(e.target.checked)} />
            指定本场主客队球衣颜色
          </label>
          {!useColors && <p className="text-slate-400">按画面自动分队。未指定颜色时，不按球衣自动绑定主客队名单。</p>}
          <div className="grid grid-cols-1 gap-3 rounded-lg border border-slate-800 bg-slate-900/50 p-3 sm:grid-cols-2">
            <div className="space-y-2">
              <div className="font-medium text-blue-300">主队</div>
              <div className="flex gap-2">
                <input disabled={!!bundle} value={homeAbbr} onChange={(e) => setHomeAbbr(e.target.value)} placeholder="DEN" className="w-20 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100" />
                <input disabled={!!bundle} value={homeName} onChange={(e) => setHomeName(e.target.value)} placeholder="Team Name" className="flex-1 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100" />
                {useColors && <input type="color" value={homeColor} onChange={(e) => setHomeColor(e.target.value)} className="h-7 w-9 cursor-pointer rounded border border-slate-700 bg-transparent" title="主队球衣颜色" />}
              </div>
            </div>
            <div className="space-y-2">
              <div className="font-medium text-rose-300">客队</div>
              <div className="flex gap-2">
                <input disabled={!!bundle} value={awayAbbr} onChange={(e) => setAwayAbbr(e.target.value)} placeholder="LAL" className="w-20 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100" />
                <input disabled={!!bundle} value={awayName} onChange={(e) => setAwayName(e.target.value)} placeholder="Team Name" className="flex-1 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100" />
                {useColors && <input type="color" value={awayColor} onChange={(e) => setAwayColor(e.target.value)} className="h-7 w-9 cursor-pointer rounded border border-slate-700 bg-transparent" title="客队球衣颜色" />}
              </div>
            </div>
          </div>

          {!bundle && <div>
            <div className="mb-1 flex items-center justify-between">
              <label className="text-slate-400">可选：球员名单 JSON（用于球衣号码自动匹配，也可上传后导入 CSV 或手动绑定）</label>
              <button
                type="button"
                onClick={() => setRosterText(DEFAULT_ROSTER_EXAMPLE)}
                className="text-blue-400 hover:underline"
              >
                填入 DEN vs LAL 示例名单
              </button>
            </div>
            <textarea
              rows={4}
              value={rosterText}
              onChange={(e) => setRosterText(e.target.value)}
              placeholder='[{"team":"home","full_name":"Nikola Jokic","jersey_number":"15"}]'
              className="w-full rounded-md border border-slate-700 bg-slate-950 p-2 font-mono text-[11px] text-slate-200"
            />
          </div>}

          <label className="flex items-center gap-2 text-slate-300">
            <input type="checkbox" checked={autoProcess} onChange={(e) => setAutoProcess(e.target.checked)} className="rounded" />
            上传后{sourceType === 'HIGHLIGHTS' ? '自动切分集锦并' : '立即'}运行本地检测、ByteTrack 追踪、球衣聚类与规则分析（不上传云端，零 API 费用）
          </label>

          {error && <div className="rounded bg-rose-950/70 p-2 text-rose-300">{error}</div>}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-slate-800 px-5 py-3">
          <button type="button" onClick={onClose} className="rounded-md border border-slate-700 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800">
            取消
          </button>
          <button
            type="submit"
            disabled={uploading || !file}
            className="rounded-md bg-blue-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-40"
          >
            {uploading ? '正在上传并解析视频元数据...' : '上传并进入分析工作台'}
          </button>
        </div>
      </form>
    </div>
  );
};
