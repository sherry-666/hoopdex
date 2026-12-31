import { type Box, placeName } from './labelPlacement';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import type {
  BallPoint,
  CourtTheme,
  EditorTool,
  OverlayOptions,
  TrackMeta,
  TrackingPayload,
  TrajectoryPoint,
} from '../types';

interface Props {
  tracking: TrackingPayload | null;
  currentTime: number;
  theme: CourtTheme;
  halfCourt: boolean;
  normalizeRight: boolean;
  courtStandard?: 'NBA' | 'FIBA';
  overlays: OverlayOptions;
  selectedTrackId: string | null;
  highlightedTrackIds: string[];
  editorTool: EditorTool;
  onSelectTrack: (trackId: string | null) => void;
  onManualEdit: (edit: {
    timestamp: number;
    track_id?: string;
    target_type: 'player_position' | 'ball_position' | 'player_add' | 'player_delete' | 'drawing';
    court_x?: number;
    court_y?: number;
    payload?: Record<string, any>;
  }) => void;
  onSyncReport?: (deltaMs: number) => void;
}

const COURT_L = 94.0;
const COURT_W = 50.0;

const THEME_COLORS: Record<
  CourtTheme,
  { bg: string; floor: string; paint: string; line: string; text: string; muted: string }
> = {
  dark: {
    bg: '#0b1120',
    floor: '#131d31',
    paint: '#1d2b45',
    line: '#94a3b8',
    text: '#f8fafc',
    muted: '#94a3b8',
  },
  wood: {
    bg: '#1c1917',
    floor: '#d9b382',
    paint: '#c69963',
    line: '#292524',
    text: '#1c1917',
    muted: '#44403c',
  },
  whiteboard: {
    bg: '#f1f5f9',
    floor: '#ffffff',
    paint: '#e2e8f0',
    line: '#1e293b',
    text: '#0f172a',
    muted: '#475569',
  },
};

interface InterpolatedPlayer {
  meta: TrackMeta;
  x: number;
  y: number;
  speed: number;
  observation_state: string;
  trail: [number, number][];
}

function getXY(pt: TrajectoryPoint, normalizeRight: boolean): [number, number] | null {
  if (normalizeRight) {
    if (pt.std_court_x != null && pt.std_court_y != null) return [pt.std_court_x, pt.std_court_y];
  }
  if (pt.court_x != null && pt.court_y != null) return [pt.court_x, pt.court_y];
  return null;
}

function convexHull(pts: [number, number][]): [number, number][] {
  if (pts.length <= 2) return pts;
  const sorted = [...pts].sort((a, b) => (a[0] === b[0] ? a[1] - b[1] : a[0] - b[0]));
  const cross = (o: [number, number], a: [number, number], b: [number, number]) =>
    (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lower: [number, number][] = [];
  for (const p of sorted) {
    while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0) lower.pop();
    lower.push(p);
  }
  const upper: [number, number][] = [];
  for (let i = sorted.length - 1; i >= 0; i--) {
    const p = sorted[i];
    while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0) upper.pop();
    upper.push(p);
  }
  upper.pop();
  lower.pop();
  return lower.concat(upper);
}

export const TacticalBoardCanvas: React.FC<Props> = ({
  tracking,
  currentTime,
  theme,
  halfCourt,
  normalizeRight,
  overlays,
  selectedTrackId,
  highlightedTrackIds,
  editorTool,
  onSelectTrack,
  onManualEdit,
  onSyncReport,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [size, setSize] = useState({ w: 720, h: 430 });
  const [draggingTrackId, setDraggingTrackId] = useState<string | null>(null);
  const [draggingBall, setDraggingBall] = useState(false);
  const [dragPos, setDragPos] = useState<[number, number] | null>(null);
  const [drawStart, setDrawStart] = useState<[number, number] | null>(null);
  const [hoverPos, setHoverPos] = useState<[number, number] | null>(null);

  // Resize observer so canvas is always razor-sharp DPR-scaled
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const w = Math.max(320, Math.floor(entry.contentRect.width));
        const h = Math.max(240, Math.floor(entry.contentRect.height));
        setSize({ w, h });
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Compute viewport mapping (court feet <-> canvas pixels)
  const viewBounds = useMemo(() => {
    const dir = normalizeRight ? 'right' : tracking?.offensive_direction || 'right';
    let xMin = 0;
    let xMax = COURT_L;
    if (halfCourt && tracking?.offensive_direction !== 'unknown') {
      if (dir === 'left') {
        xMin = 0;
        xMax = 47.0;
      } else {
        xMin = 47.0;
        xMax = COURT_L;
      }
    }
    const padX = 28;
    const padY = 34;
    const availW = size.w - padX * 2;
    const availH = size.h - padY * 2;
    const spanX = xMax - xMin;
    const spanY = COURT_W;
    const scale = Math.min(availW / spanX, availH / spanY);
    const ox = (size.w - spanX * scale) / 2;
    const oy = (size.h - spanY * scale) / 2;
    return { xMin, xMax, scale, ox, oy };
  }, [size, halfCourt, normalizeRight, tracking?.offensive_direction]);

  const toCanvas = (cx: number, cy: number): [number, number] => [
    viewBounds.ox + (cx - viewBounds.xMin) * viewBounds.scale,
    viewBounds.oy + cy * viewBounds.scale,
  ];

  // The same 180-degree rotation converts raw coordinates to the normalized view and back.
  const rotate = (x: number, y: number): [number, number] =>
    normalizeRight && tracking?.offensive_direction === 'left'
      ? [(tracking.court_length ?? COURT_L) - x, (tracking.court_width ?? COURT_W) - y]
      : [x, y];
  const rawToCanvas = (x: number, y: number) => toCanvas(...rotate(x, y));

  const toCourt = (px: number, py: number): [number, number] => [
    Math.max(0, Math.min(COURT_L, viewBounds.xMin + (px - viewBounds.ox) / viewBounds.scale)),
    Math.max(0, Math.min(COURT_W, (py - viewBounds.oy) / viewBounds.scale)),
  ];

  // Interpolate players & ball strictly from current video timestamp
  const { players, ballPos, ballHandlerId, ballIsEstimated } = useMemo(() => {
    if (!tracking) {
      return { players: [] as InterpolatedPlayer[], ballPos: null as [number, number] | null, ballHandlerId: null as string | null, ballIsEstimated: false };
    }
    const trailSec =
      overlays.trailMode === '1s' ? 1.0 :
      overlays.trailMode === '3s' ? 3.0 :
      overlays.trailMode === '5s' ? 5.0 :
      overlays.trailMode === 'full' ? 999.0 : 0.0;

    const metaMap = new Map<string, TrackMeta>();
    tracking.tracks.forEach((tr) => metaMap.set(tr.track_id, tr));

    const activePlayers: InterpolatedPlayer[] = [];
    for (const [tid, pts] of Object.entries(tracking.trajectories)) {
      const meta = metaMap.get(tid);
      if (!meta || !pts || pts.length === 0) continue;
      if (meta.team_side === 'referee') continue;
      // Filter points with valid court coordinates
      const valid = pts.filter((p) => getXY(p, normalizeRight) !== null);
      if (valid.length === 0) continue;
      if (currentTime < valid[0].timestamp - 0.15 || currentTime > valid[valid.length - 1].timestamp + 0.15) {
        continue;
      }
      // Binary search for currentTime
      let lo = 0;
      let hi = valid.length - 1;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (valid[mid].timestamp < currentTime) lo = mid + 1;
        else hi = mid;
      }
      let cx = 0;
      let cy = 0;
      let spd = 0;
      let obs = valid[lo].observation_state;
      if (lo === 0) {
        const xy = getXY(valid[0], normalizeRight)!;
        cx = xy[0]; cy = xy[1]; spd = valid[0].speed_fps;
      } else {
        const p0 = valid[lo - 1];
        const p1 = valid[lo];
        const dt = p1.timestamp - p0.timestamp;
        if (dt > 0.9) continue; // Respect missing gap ceiling
        const alpha = Math.max(0, Math.min(1, (currentTime - p0.timestamp) / Math.max(1e-5, dt)));
        const xy0 = getXY(p0, normalizeRight)!;
        const xy1 = getXY(p1, normalizeRight)!;
        cx = xy0[0] * (1 - alpha) + xy1[0] * alpha;
        cy = xy0[1] * (1 - alpha) + xy1[1] * alpha;
        spd = p0.speed_fps * (1 - alpha) + p1.speed_fps * alpha;
        if (alpha < 1 && (p0.observation_state === 'interpolated' || p1.observation_state === 'interpolated')) {
          obs = 'interpolated';
        }
      }

      if (draggingTrackId === tid && dragPos) {
        cx = dragPos[0];
        cy = dragPos[1];
      } else {
        if (cx < -2.0 || cx > COURT_L + 2.0 || cy < -2.0 || cy > COURT_W + 2.0) continue;
        cx = Math.max(0.4, Math.min(COURT_L - 0.4, cx));
        cy = Math.max(0.4, Math.min(COURT_W - 0.4, cy));
      }

      const trail: [number, number][] = [];
      if (trailSec > 0 || tid === selectedTrackId || highlightedTrackIds.includes(tid)) {
        const win = (tid === selectedTrackId || highlightedTrackIds.includes(tid)) ? 999.0 : trailSec;
        for (const p of valid) {
          if (p.timestamp >= currentTime - win && p.timestamp <= currentTime) {
            const xy = getXY(p, normalizeRight);
            if (xy) trail.push(xy);
          }
        }
        trail.push([cx, cy]);
      }

      activePlayers.push({ meta, x: cx, y: cy, speed: spd, observation_state: obs, trail });
    }

    // Ball interpolation
    let bPos: [number, number] | null = null;
    let bHandler: string | null = null;
    let bEst = false;
    if (tracking.ball && tracking.ball.length > 0) {
      let nearest: BallPoint = tracking.ball[0];
      let minDt = Math.abs(nearest.timestamp - currentTime);
      for (const b of tracking.ball) {
        const d = Math.abs(b.timestamp - currentTime);
        if (d < minDt) {
          minDt = d;
          nearest = b;
        }
      }
      if (minDt <= 0.45) {
        bHandler = nearest.source === 'manual' ? null : nearest.ball_handler_track_id;
        bEst = nearest.is_airborne_estimated;
        const bx = normalizeRight ? (nearest.std_court_x ?? nearest.estimated_court_x) : nearest.estimated_court_x;
        const by = normalizeRight ? (nearest.std_court_y ?? nearest.estimated_court_y) : nearest.estimated_court_y;
        if (bx != null && by != null) bPos = [bx, by];
      }
    }
    if (draggingBall && dragPos) {
      bPos = dragPos;
      bHandler = null;
    }

    return { players: activePlayers, ballPos: bPos, ballHandlerId: bHandler, ballIsEstimated: bEst };
  }, [tracking, currentTime, overlays.trailMode, normalizeRight, selectedTrackId, highlightedTrackIds, draggingTrackId, draggingBall, dragPos]);

  // Draw court, overlays, players, ball, manual drawings
  useEffect(() => {
    const t0 = performance.now();
    const canvas = canvasRef.current;
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.floor(size.w * dpr);
    canvas.height = Math.floor(size.h * dpr);
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const pal = THEME_COLORS[theme];
    ctx.fillStyle = pal.bg;
    ctx.fillRect(0, 0, size.w, size.h);

    const [c0x, c0y] = toCanvas(0, 0);
    const [cLx, cWy] = toCanvas(COURT_L, COURT_W);
    const s = viewBounds.scale;

    // Clip to visible court viewport with generous margin for corner player names
    ctx.save();
    const [v0x, v0y] = toCanvas(viewBounds.xMin, 0);
    const [v1x, v1y] = toCanvas(viewBounds.xMax, COURT_W);
    ctx.beginPath();
    ctx.rect(v0x - 24, v0y - 22, v1x - v0x + 48, v1y - v0y + 52);
    ctx.clip();

    // Hardwood floor
    ctx.fillStyle = pal.floor;
    ctx.fillRect(c0x, c0y, cLx - c0x, cWy - c0y);

    // Subtle wood plank stripes in wood theme
    if (theme === 'wood') {
      ctx.fillStyle = 'rgba(0,0,0,0.035)';
      for (let y = 0; y < COURT_W; y += 2.5) {
        const [, py] = toCanvas(0, y);
        ctx.fillRect(c0x, py, cLx - c0x, 1.2 * s);
      }
    }

    // Paints
    ctx.fillStyle = pal.paint;
    const [lpX, lpY] = toCanvas(0, 17);
    ctx.fillRect(lpX, lpY, 19 * s, 16 * s);
    const [rpX, rpY] = toCanvas(COURT_L - 19, 17);
    ctx.fillRect(rpX, rpY, 19 * s, 16 * s);

    // Court Lines
    ctx.strokeStyle = pal.line;
    ctx.lineWidth = 1.6;
    ctx.strokeRect(c0x, c0y, cLx - c0x, cWy - c0y);

    // Half-court line & center circle
    const [hx, hy0] = toCanvas(COURT_L / 2, 0);
    const [, hy1] = toCanvas(COURT_L / 2, COURT_W);
    ctx.beginPath();
    ctx.moveTo(hx, hy0);
    ctx.lineTo(hx, hy1);
    ctx.stroke();

    const [ccx, ccy] = toCanvas(COURT_L / 2, COURT_W / 2);
    ctx.beginPath();
    ctx.arc(ccx, ccy, 6 * s, 0, Math.PI * 2);
    ctx.stroke();

    // Paints, FT circles, Restricted areas, Hoops, 3PT lines
    const drawSide = (isRight: boolean) => {
      const bx = isRight ? COURT_L : 0;
      const dir = isRight ? -1 : 1;
      const ftX = bx + dir * 19;
      const hoopX = bx + dir * 5.25;
      const boardX = bx + dir * 4.0;

      // Paint box
      const [px0, py0] = toCanvas(Math.min(bx, ftX), 17);
      ctx.strokeRect(px0, py0, 19 * s, 16 * s);

      // FT circle
      const [ftCx, ftCy] = toCanvas(ftX, 25);
      ctx.beginPath();
      ctx.arc(ftCx, ftCy, 6 * s, 0, Math.PI * 2);
      ctx.stroke();

      // Restricted area arc
      const [hCx, hCy] = toCanvas(hoopX, 25);
      ctx.beginPath();
      ctx.arc(hCx, hCy, 4 * s, isRight ? Math.PI / 2 : -Math.PI / 2, isRight ? (3 * Math.PI) / 2 : Math.PI / 2);
      ctx.stroke();

      // 3PT corner lines + arc
      const c3x = bx + dir * 14;
      const [t0x, t0y] = toCanvas(bx, 3);
      const [t1x, t1y] = toCanvas(c3x, 3);
      ctx.beginPath();
      ctx.moveTo(t0x, t0y);
      ctx.lineTo(t1x, t1y);
      ctx.stroke();
      const [b0x, b0y] = toCanvas(bx, COURT_W - 3);
      const [b1x, b1y] = toCanvas(c3x, COURT_W - 3);
      ctx.beginPath();
      ctx.moveTo(b0x, b0y);
      ctx.lineTo(b1x, b1y);
      ctx.stroke();

      const maxAng = Math.asin((25 - 3) / 23.75);
      ctx.beginPath();
      if (!isRight) {
        ctx.arc(hCx, hCy, 23.75 * s, -maxAng, maxAng);
      } else {
        ctx.arc(hCx, hCy, 23.75 * s, Math.PI - maxAng, Math.PI + maxAng);
      }
      ctx.stroke();

      // Backboard & rim
      const [bbX, bbY0] = toCanvas(boardX, 22);
      const [, bbY1] = toCanvas(boardX, 28);
      ctx.save();
      ctx.lineWidth = 2.6;
      ctx.beginPath();
      ctx.moveTo(bbX, bbY0);
      ctx.lineTo(bbX, bbY1);
      ctx.stroke();
      ctx.strokeStyle = '#f97316';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(hCx, hCy, Math.max(3.5, 0.75 * s), 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    };
    drawSide(false);
    drawSide(true);

    // Optional: Camera visible court frustum
    if (overlays.showCameraFrustum && tracking?.visible_polygon_court && tracking.visible_polygon_court.length >= 3) {
      ctx.save();
      ctx.fillStyle = 'rgba(56, 189, 248, 0.08)';
      ctx.strokeStyle = 'rgba(56, 189, 248, 0.45)';
      ctx.setLineDash([5, 4]);
      ctx.beginPath();
      tracking.visible_polygon_court.forEach(([x, y], i) => {
        const [px, py] = rawToCanvas(x, y);
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
      ctx.restore();
    }

    const offPlayers = players.filter((p) => p.meta.team_side === 'offense');
    const defPlayers = players.filter((p) => p.meta.team_side === 'defense');

    // Optional: Offensive Spacing Convex Hull
    if (overlays.showSpacingHull && offPlayers.length >= 3) {
      const hull = convexHull(offPlayers.map((p) => [p.x, p.y]));
      if (hull.length >= 3) {
        ctx.save();
        ctx.fillStyle = 'rgba(59, 130, 246, 0.14)';
        ctx.strokeStyle = 'rgba(59, 130, 246, 0.55)';
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        hull.forEach(([x, y], i) => {
          const [px, py] = toCanvas(x, y);
          if (i === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        });
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
        ctx.restore();
      }
    }

    // Optional: Analytical Estimate of Defensive Coverage Zones (explicitly shaded soft translucent)
    if (overlays.showDefCoverageEstimate && defPlayers.length > 0) {
      ctx.save();
      for (const d of defPlayers) {
        const [px, py] = rawToCanvas(d.x, d.y);
        const grad = ctx.createRadialGradient(px, py, 4, px, py, 6.5 * s);
        grad.addColorStop(0, 'rgba(239, 68, 68, 0.22)');
        grad.addColorStop(1, 'rgba(239, 68, 68, 0.0)');
        ctx.fillStyle = grad;
        ctx.beginPath();
        ctx.arc(px, py, 6.5 * s, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }

    // Optional: Player Spacing lines (feet between nearest offensive teammates)
    if (overlays.showSpacing && offPlayers.length >= 2) {
      ctx.save();
      ctx.strokeStyle = 'rgba(148, 163, 184, 0.45)';
      ctx.setLineDash([3, 3]);
      ctx.font = '10px ui-monospace, monospace';
      ctx.fillStyle = '#93c5fd';
      for (let i = 0; i < offPlayers.length; i++) {
        let bestJ = -1;
        let bestD = 1e9;
        for (let j = i + 1; j < offPlayers.length; j++) {
          const d = Math.hypot(offPlayers[i].x - offPlayers[j].x, offPlayers[i].y - offPlayers[j].y);
          if (d < bestD) {
            bestD = d;
            bestJ = j;
          }
        }
        if (bestJ >= 0 && bestD < 28) {
          const [x0, y0] = toCanvas(offPlayers[i].x, offPlayers[i].y);
          const [x1, y1] = toCanvas(offPlayers[bestJ].x, offPlayers[bestJ].y);
          ctx.beginPath();
          ctx.moveTo(x0, y0);
          ctx.lineTo(x1, y1);
          ctx.stroke();
          ctx.fillText(`${bestD.toFixed(1)}ft`, (x0 + x1) / 2 - 12, (y0 + y1) / 2 - 3);
        }
      }
      ctx.restore();
    }

    // Optional: Matchup lines (nearest defender per offensive player) & Open Shooters
    if ((overlays.showMatchups || overlays.showOpenShooters) && offPlayers.length > 0 && defPlayers.length > 0) {
      ctx.save();
      for (const o of offPlayers) {
        let nearest = defPlayers[0];
        let minD = Math.hypot(o.x - nearest.x, o.y - nearest.y);
        for (const d of defPlayers) {
          const dist = Math.hypot(o.x - d.x, o.y - d.y);
          if (dist < minD) {
            minD = dist;
            nearest = d;
          }
        }
        if (overlays.showMatchups) {
          const [ox, oy] = toCanvas(o.x, o.y);
          const [dx, dy] = toCanvas(nearest.x, nearest.y);
          ctx.strokeStyle = 'rgba(248, 113, 113, 0.5)';
          ctx.setLineDash([4, 4]);
          ctx.lineWidth = 1.2;
          ctx.beginPath();
          ctx.moveTo(ox, oy);
          ctx.lineTo(dx, dy);
          ctx.stroke();
        }
        if (overlays.showOpenShooters && minD >= 7.5) {
          const [ox, oy] = toCanvas(o.x, o.y);
          ctx.strokeStyle = '#10b981';
          ctx.setLineDash([]);
          ctx.lineWidth = 2.2;
          ctx.beginPath();
          ctx.arc(ox, oy, 18, 0, Math.PI * 2);
          ctx.stroke();
        }
      }
      ctx.restore();
    }

    // Movement Trails (solid arrows for observed paths)
    for (const p of players) {
      if (p.trail.length < 2) continue;
      const isHi = p.meta.track_id === selectedTrackId || highlightedTrackIds.includes(p.meta.track_id);
      ctx.save();
      ctx.strokeStyle =
        p.meta.team_color_hex ||
        (p.meta.team_side === 'offense' ? '#3b82f6' : p.meta.team_side === 'defense' ? '#ef4444' : '#94a3b8');
      ctx.globalAlpha = isHi ? 0.92 : 0.55;
      ctx.lineWidth = isHi ? 3.0 : 1.8;
      ctx.beginPath();
      p.trail.forEach(([x, y], i) => {
        const [px, py] = rawToCanvas(x, y);
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.stroke();
      ctx.restore();
    }

    // Ball path trail
    if (overlays.showBallPath && tracking?.ball && tracking.ball.length > 1) {
      ctx.save();
      ctx.strokeStyle = 'rgba(249, 115, 22, 0.65)';
      ctx.lineWidth = 1.6;
      ctx.setLineDash([4, 3]);
      ctx.beginPath();
      let started = false;
      for (const b of tracking.ball) {
        if (b.timestamp > currentTime || b.timestamp < currentTime - 4.0) continue;
        const bx = normalizeRight ? (b.std_court_x ?? b.estimated_court_x) : b.estimated_court_x;
        const by = normalizeRight ? (b.std_court_y ?? b.estimated_court_y) : b.estimated_court_y;
        if (bx == null || by == null) continue;
        const [px, py] = toCanvas(bx, by);
        if (!started) {
          ctx.moveTo(px, py);
          started = true;
        } else {
          ctx.lineTo(px, py);
        }
      }
      ctx.stroke();
      ctx.restore();
    }

    // Helper: arrow drawer
    const drawArrow = (x0: number, y0: number, x1: number, y1: number, color: string, dashed: boolean) => {
      ctx.save();
      ctx.strokeStyle = color;
      ctx.fillStyle = color;
      ctx.lineWidth = 2.2;
      if (dashed) ctx.setLineDash([6, 4]);
      ctx.beginPath();
      ctx.moveTo(x0, y0);
      ctx.lineTo(x1, y1);
      ctx.stroke();
      ctx.setLineDash([]);
      const ang = Math.atan2(y1 - y0, x1 - x0);
      const head = 8;
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x1 - head * Math.cos(ang - Math.PI / 6), y1 - head * Math.sin(ang - Math.PI / 6));
      ctx.lineTo(x1 - head * Math.cos(ang + Math.PI / 6), y1 - head * Math.sin(ang + Math.PI / 6));
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    };

    // Tactical Events Overlay (Passes, Shots, Screens, Help Vectors)
    if (tracking?.events) {
      for (const ev of tracking.events) {
        const active = currentTime >= ev.start_time - 0.4 && currentTime <= (ev.end_time ?? ev.start_time) + 1.8;
        if (!active) continue;
        if (ev.event_type === 'pass' && overlays.showPassPaths && ev.court_x != null && ev.end_court_x != null && ev.court_y != null && ev.end_court_y != null) {
          const [x0, y0] = rawToCanvas(ev.court_x, ev.court_y);
          const [x1, y1] = rawToCanvas(ev.end_court_x, ev.end_court_y);
          drawArrow(x0, y0, x1, y1, '#f59e0b', true);
        } else if (ev.event_type === 'shot' && overlays.showShotPaths && ev.court_x != null && ev.end_court_x != null && ev.court_y != null && ev.end_court_y != null) {
          const [x0, y0] = rawToCanvas(ev.court_x, ev.court_y);
          const [x1, y1] = rawToCanvas(ev.end_court_x, ev.end_court_y);
          drawArrow(x0, y0, x1, y1, '#fb7185', true);
        } else if (ev.event_type === 'screen' && overlays.showScreens && ev.court_x != null && ev.court_y != null) {
          const [sx, sy] = rawToCanvas(ev.court_x, ev.court_y);
          ctx.save();
          ctx.strokeStyle = '#38bdf8';
          ctx.lineWidth = 3;
          ctx.beginPath();
          ctx.moveTo(sx - 10, sy - 8);
          ctx.lineTo(sx + 10, sy - 8);
          ctx.moveTo(sx, sy - 8);
          ctx.lineTo(sx, sy + 7);
          ctx.stroke();
          ctx.restore();
        } else if ((ev.event_type === 'drive' || ev.event_type === 'cut') && overlays.showHelpVectors && ev.court_x != null && ev.end_court_x != null && ev.court_y != null && ev.end_court_y != null) {
          const [x0, y0] = rawToCanvas(ev.court_x, ev.court_y);
          const [x1, y1] = rawToCanvas(ev.end_court_x, ev.end_court_y);
          drawArrow(x0, y0, x1, y1, '#34d399', false);
        }
      }
    }

    // Manual drawings (arrows, screens, circles, notes saved separately)
    if (tracking?.manual_drawings) {
      for (const d of tracking.manual_drawings) {
        const [x1, y1] = rawToCanvas(d.x1, d.y1);
        const [x2, y2] = d.x2 != null && d.y2 != null ? rawToCanvas(d.x2, d.y2) : [x1, y1];
        if (d.tool === 'draw_move') drawArrow(x1, y1, x2, y2, d.color || '#60a5fa', false);
        else if (d.tool === 'draw_pass') drawArrow(x1, y1, x2, y2, d.color || '#fbbf24', true);
        else if (d.tool === 'mark_screen') {
          ctx.save();
          ctx.strokeStyle = '#22d3ee';
          ctx.lineWidth = 3.2;
          ctx.beginPath();
          ctx.moveTo(x1 - 11, y1);
          ctx.lineTo(x1 + 11, y1);
          ctx.moveTo(x1, y1);
          ctx.lineTo(x1, y1 + 12);
          ctx.stroke();
          ctx.restore();
        } else if (d.tool === 'circle_breakdown') {
          ctx.save();
          ctx.strokeStyle = '#f43f5e';
          ctx.fillStyle = 'rgba(244, 63, 94, 0.16)';
          ctx.lineWidth = 2.2;
          const r = Math.max(18, Math.hypot(x2 - x1, y2 - y1));
          ctx.beginPath();
          ctx.arc(x1, y1, r, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
          ctx.restore();
        } else if (d.tool === 'text_note' && d.text) {
          ctx.save();
          ctx.font = 'bold 12px sans-serif';
          const tw = ctx.measureText(d.text).width;
          ctx.fillStyle = 'rgba(15, 23, 42, 0.88)';
          ctx.fillRect(x1 - 4, y1 - 14, tw + 10, 20);
          ctx.fillStyle = '#fde047';
          ctx.fillText(d.text, x1 + 1, y1);
          ctx.restore();
        }
      }
    }

    // Live rubberband while drawing
    if (drawStart && hoverPos) {
      const [x1, y1] = toCanvas(drawStart[0], drawStart[1]);
      const [x2, y2] = toCanvas(hoverPos[0], hoverPos[1]);
      if (editorTool === 'draw_move') drawArrow(x1, y1, x2, y2, '#60a5fa', false);
      else if (editorTool === 'draw_pass') drawArrow(x1, y1, x2, y2, '#fbbf24', true);
      else if (editorTool === 'circle_breakdown') {
        ctx.save();
        ctx.strokeStyle = '#f43f5e';
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(x1, y1, Math.max(14, Math.hypot(x2 - x1, y2 - y1)), 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      }
    }

    // Draw Tracked Players with automatic label collision avoidance
    const placedLabels: Box[] = players.map(p => {
      const [x, y] = toCanvas(p.x, p.y);
      return [x - 16, y - 16, x + 16, y + 16];
    });
    if (ballPos) {
      const [x, y] = toCanvas(...ballPos);
      placedLabels.push([x - 10, y - 10, x + 10, y + 10]);
    }
    for (const p of players) {
      const [px, py] = toCanvas(p.x, p.y);
      const isOff = p.meta.team_side === 'offense';
      const isDef = p.meta.team_side === 'defense';
      const baseColor = p.meta.team_color_hex || (isOff ? '#2563eb' : isDef ? '#dc2626' : '#64748b');
      const radius = isOff || isDef ? 13 : 9;
      const isSelected = p.meta.track_id === selectedTrackId;
      const isHi = highlightedTrackIds.includes(p.meta.track_id);
      const isHandler = p.meta.track_id === ballHandlerId;
      const isEstimated = p.observation_state === 'interpolated';

      ctx.save();
      // Ball handler high-contrast double-ring orange glow halo
      if (isHandler) {
        ctx.strokeStyle = '#f97316';
        ctx.lineWidth = 3.2;
        ctx.beginPath();
        ctx.arc(px, py, radius + 6.5, 0, Math.PI * 2);
        ctx.stroke();
        ctx.strokeStyle = '#ffffff';
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.arc(px, py, radius + 3.5, 0, Math.PI * 2);
        ctx.stroke();
      }
      // Selection / Tactical evidence highlight halo
      if (isSelected || isHi) {
        ctx.strokeStyle = '#38bdf8';
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        ctx.arc(px, py, radius + (isHandler ? 9 : 5), 0, Math.PI * 2);
        ctx.stroke();
      }

      ctx.globalAlpha = isEstimated ? 0.55 : 0.96;
      ctx.fillStyle = baseColor;
      ctx.beginPath();
      ctx.arc(px, py, radius, 0, Math.PI * 2);
      ctx.fill();

      const hexClean = baseColor.replace('#', '');
      const rC = parseInt(hexClean.slice(0, 2), 16) || 0;
      const gC = parseInt(hexClean.slice(2, 4), 16) || 0;
      const bC = parseInt(hexClean.slice(4, 6), 16) || 0;
      const isLightJersey = 0.299 * rC + 0.587 * gC + 0.114 * bC > 175;

      ctx.globalAlpha = 1;
      ctx.strokeStyle = p.observation_state === 'manual' ? '#facc15' : isLightJersey ? '#1e293b' : '#f8fafc';
      ctx.lineWidth = isSelected ? 2.6 : 1.8;
      if (isEstimated) ctx.setLineDash([3, 3]);
      ctx.stroke();
      ctx.setLineDash([]);

      // Unconfirmed identity subtle indicator dot
      if (!p.meta.is_confirmed && (isOff || isDef || p.meta.player_id || p.meta.jersey_number)) {
        ctx.fillStyle = '#fbbf24';
        ctx.beginPath();
        ctx.arc(px + radius * 0.72, py - radius * 0.72, 3.2, 0, Math.PI * 2);
        ctx.fill();
      }

      // Jersey number inside circle (auto high-contrast for white jerseys)
      if (overlays.showNumbers) {
        ctx.fillStyle = isLightJersey ? '#0f172a' : '#ffffff';
        ctx.font = 'bold 10px ui-sans-serif, system-ui, sans-serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(p.meta.jersey_number || String(p.meta.track_num), px, py + 0.5);
      }

      // Player name below circle with collision avoidance
      if (overlays.showNames) {
        const label = p.meta.display_name;
        ctx.font = '600 10.5px ui-sans-serif, system-ui, sans-serif';
        const tw = ctx.measureText(label).width;
        const box = placeName(px, py, tw, size.w, size.h, placedLabels);
        if (!box) {
          ctx.restore();
          continue;
        }
        placedLabels.push(box);
        const lx = box[0] + 3;
        const ly = box[1] + 11;
        if (Math.abs(lx + tw / 2 - px) > 16 || Math.abs(ly - py) > 32) {
          ctx.strokeStyle = pal.muted;
          ctx.lineWidth = 1;
          ctx.beginPath();
          const endX = Math.max(box[0], Math.min(box[2], px));
          const endY = Math.max(box[1], Math.min(box[3], py));
          const angle = Math.atan2(endY - py, endX - px);
          ctx.moveTo(px + Math.cos(angle) * 16, py + Math.sin(angle) * 16);
          ctx.lineTo(endX, endY);
          ctx.stroke();
        }
        ctx.fillStyle = theme === 'whiteboard' ? 'rgba(255,255,255,0.82)' : 'rgba(9, 13, 22, 0.78)';
        ctx.fillRect(box[0], box[1], box[2] - box[0], 14);
        ctx.fillStyle = theme === 'whiteboard' ? '#0f172a' : '#f1f5f9';
        ctx.textAlign = 'left';
        ctx.textBaseline = 'alphabetic';
        ctx.fillText(label, lx, ly);
      }
      ctx.restore();
    }

    // Basketball marker (offset to handler's upper-right hand when held so jersey number stays 100% readable)
    if (ballPos) {
      const handlerPlayer = !ballIsEstimated && ballHandlerId ? players.find((p) => p.meta.track_id === ballHandlerId) : null;
      let [bx, by] = toCanvas(ballPos[0], ballPos[1]);
      if (handlerPlayer) {
        const [hx, hy] = toCanvas(handlerPlayer.x, handlerPlayer.y);
        bx = hx + 12;
        by = hy - 10;
      }
      ctx.save();
      ctx.fillStyle = '#0f172a';
      ctx.beginPath();
      ctx.arc(bx, by, 7.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = '#f97316';
      ctx.beginPath();
      ctx.arc(bx, by, 6.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = ballIsEstimated ? '#fde047' : '#ffffff';
      ctx.lineWidth = 1.4;
      if (ballIsEstimated) ctx.setLineDash([2, 2]);
      ctx.stroke();
      ctx.restore();
    }

    ctx.restore();

    // Subtle footer telemetry
    ctx.fillStyle = pal.muted;
    ctx.font = '10px ui-monospace, monospace';
    ctx.fillText(
      `t=${currentTime.toFixed(2)}s | Players: ${players.length}${ballIsEstimated ? ' | Ball: airborne est.' : ''}${overlays.showDefCoverageEstimate ? ' | Def zones: analytical estimate' : ''}`,
      12,
      size.h - 7
    );

    if (onSyncReport) {
      onSyncReport(Math.max(0, performance.now() - t0));
    }
  }, [size, theme, viewBounds, normalizeRight, players, ballPos, ballHandlerId, ballIsEstimated, overlays, selectedTrackId, highlightedTrackIds, tracking, currentTime, drawStart, hoverPos, editorTool]);

  const getPointerCourtPos = (e: React.MouseEvent<HTMLCanvasElement>): [number, number] => {
    const rect = e.currentTarget.getBoundingClientRect();
    return toCourt(e.clientX - rect.left, e.clientY - rect.top);
  };

  const handleMouseDown = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - rect.left;
    const py = e.clientY - rect.top;
    const [cx, cy] = toCourt(px, py);
    const [rawX, rawY] = rotate(cx, cy);

    // Check hit on ball first in move_ball mode
    if (editorTool === 'move_ball' && ballPos) {
      const [bx, by] = toCanvas(ballPos[0], ballPos[1]);
      if (Math.hypot(px - bx, py - by) <= 18) {
        setDraggingBall(true);
        setDragPos([cx, cy]);
        return;
      }
    }

    // Check hit on any player circle
    let hitPlayer: InterpolatedPlayer | null = null;
    for (const p of players) {
      const [ppx, ppy] = toCanvas(p.x, p.y);
      if (Math.hypot(px - ppx, py - ppy) <= 18) {
        hitPlayer = p;
        break;
      }
    }

    if (editorTool === 'delete_player' && hitPlayer) {
      onManualEdit({ timestamp: currentTime, track_id: hitPlayer.meta.track_id, target_type: 'player_delete' });
      return;
    }

    if (editorTool === 'add_player') {
      const name = window.prompt('输入新增球员姓名 / Player Name:', 'New Player');
      if (!name) return;
      const num = window.prompt('球衣号码 / Jersey #:', '0') || '';
      const side = window.confirm('属于进攻方吗？(确定=进攻 / 取消=防守)') ? 'offense' : 'defense';
      onManualEdit({
        timestamp: currentTime,
        target_type: 'player_add',
        court_x: rawX,
        court_y: rawY,
        payload: { display_name: name, jersey_number: num, team_side: side },
      });
      return;
    }

    if (editorTool === 'mark_screen') {
      onManualEdit({
        timestamp: currentTime,
        target_type: 'drawing',
        payload: { tool: 'mark_screen', x1: rawX, y1: rawY },
      });
      return;
    }

    if (editorTool === 'text_note') {
      const text = window.prompt('输入战术注释 / Tactical Note:', 'Help late');
      if (!text) return;
      onManualEdit({
        timestamp: currentTime,
        target_type: 'drawing',
        payload: { tool: 'text_note', x1: rawX, y1: rawY, text },
      });
      return;
    }

    if (editorTool === 'draw_move' || editorTool === 'draw_pass' || editorTool === 'circle_breakdown') {
      setDrawStart([cx, cy]);
      setHoverPos([cx, cy]);
      return;
    }

    if (hitPlayer) {
      onSelectTrack(hitPlayer.meta.track_id);
      if (editorTool === 'move_player') {
        setDraggingTrackId(hitPlayer.meta.track_id);
        setDragPos([cx, cy]);
      }
    } else if (editorTool === 'select') {
      onSelectTrack(null);
    }
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const pos = getPointerCourtPos(e);
    if (draggingTrackId || draggingBall) {
      setDragPos(pos);
    } else if (drawStart) {
      setHoverPos(pos);
    }
  };

  const handleMouseUp = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const pos = rotate(...getPointerCourtPos(e));
    if (draggingTrackId) {
      onManualEdit({
        timestamp: currentTime,
        track_id: draggingTrackId,
        target_type: 'player_position',
        court_x: pos[0],
        court_y: pos[1],
      });
      setDraggingTrackId(null);
      setDragPos(null);
    } else if (draggingBall) {
      onManualEdit({
        timestamp: currentTime,
        target_type: 'ball_position',
        court_x: pos[0],
        court_y: pos[1],
      });
      setDraggingBall(false);
      setDragPos(null);
    } else if (drawStart) {
      onManualEdit({
        timestamp: currentTime,
        target_type: 'drawing',
        payload: { tool: editorTool, x1: rotate(...drawStart)[0], y1: rotate(...drawStart)[1], x2: pos[0], y2: pos[1] },
      });
      setDrawStart(null);
      setHoverPos(null);
    }
  };

  return (
    <div ref={containerRef} className="relative h-full w-full select-none overflow-hidden rounded-lg border border-slate-800 bg-[#0b1120]">
      <canvas
        ref={canvasRef}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        className={`h-full w-full ${editorTool === 'select' ? 'cursor-pointer' : 'cursor-crosshair'}`}
      />
      {!tracking?.has_calibration && (
        <div className="pointer-events-none absolute inset-x-4 top-3 rounded-md border border-amber-500/40 bg-amber-950/85 px-3 py-2 text-xs text-amber-200 backdrop-blur">
          当前回合尚无有效球场标定（未生成虚假坐标）。请点击上方「球场标定」添加至少 4 组对应点。
        </div>
      )}
    </div>
  );
};
