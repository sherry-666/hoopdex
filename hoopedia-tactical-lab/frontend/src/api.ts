import type { CourtLandmark, JobStatus, PossessionItem, TrackingPayload, VideoItem } from './types';

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      const body = await resp.json();
      detail = body.detail || body.message || JSON.stringify(body);
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return resp.json() as Promise<T>;
}

export const api = {
  getSystemStatus: () => request<any>('/api/system/status'),
  getTaxonomy: () => request<any>('/api/taxonomy'),
  getDashboard: () => request<any>('/api/analytics/dashboard'),

  // Videos
  listVideos: () => request<VideoItem[]>('/api/videos'),
  getVideoDetail: (videoId: string) => request<any>(`/api/videos/${videoId}`),
  uploadVideo: (formData: FormData) =>
    request<VideoItem>('/api/videos/upload', { method: 'POST', body: formData }),
  processVideo: (videoId: string, body: Record<string, any>) =>
    request<JobStatus>(`/api/videos/${videoId}/process`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  deleteVideo: (videoId: string) =>
    request<{ deleted: boolean }>(`/api/videos/${videoId}`, { method: 'DELETE' }),

  // Jobs
  getJob: (jobId: string) => request<JobStatus>(`/api/jobs/${jobId}`),
  cancelJob: (jobId: string) => request<any>(`/api/jobs/${jobId}/cancel`, { method: 'POST' }),

  // Possessions
  createPossession: (body: Record<string, any>) =>
    request<PossessionItem>('/api/possessions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  updatePossession: (id: string, body: Record<string, any>) =>
    request<PossessionItem>(`/api/possessions/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  deletePossession: (id: string) =>
    request<any>(`/api/possessions/${id}`, { method: 'DELETE' }),
  splitPossession: (id: string, split_time: number) =>
    request<PossessionItem[]>(`/api/possessions/${id}/split`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ split_time }),
    }),
  mergePossession: (id: string, other_possession_id: string) =>
    request<PossessionItem>(`/api/possessions/${id}/merge`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ other_possession_id }),
    }),
  getTracking: (id: string) => request<TrackingPayload>(`/api/possessions/${id}/tracking`),
  getTactics: (id: string) => request<any>(`/api/possessions/${id}/tactics`),
  analyzePossession: (id: string, body: Record<string, any>) =>
    request<any>(`/api/possessions/${id}/analyze`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  reviewPossession: (id: string, body: Record<string, any>) =>
    request<any>(`/api/possessions/${id}/review`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  addManualEdit: (id: string, body: Record<string, any>) =>
    request<any>(`/api/possessions/${id}/manual-edit`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  undoManualEdit: (id: string) =>
    request<any>(`/api/possessions/${id}/manual-edit/undo`, { method: 'POST' }),
  redoManualEdit: (id: string) =>
    request<any>(`/api/possessions/${id}/manual-edit/redo`, { method: 'POST' }),

  // Calibration
  getLandmarks: (standard = 'NBA') =>
    request<{ standard: string; spec: Record<string, number>; landmarks: CourtLandmark[] }>(
      `/api/calibration/landmarks?standard=${standard}`
    ),
  previewCalibration: (body: Record<string, any>) =>
    request<any>('/api/calibration/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  saveCalibration: (body: Record<string, any>) =>
    request<any>('/api/calibration/save', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  listCalibrations: (videoId: string, possessionId?: string) =>
    request<any[]>(
      `/api/calibration/video/${videoId}${possessionId ? `?possession_id=${possessionId}` : ''}`
    ),
  autoCalibrate: (videoId: string, timestamp: number, possessionId?: string) =>
    request<any>(
      `/api/calibration/auto?video_id=${videoId}&timestamp=${timestamp}${possessionId ? `&possession_id=${possessionId}` : ''}`,
      { method: 'POST' }
    ),

  // Tracks & Rosters
  updateTrackIdentity: (trackId: string, body: Record<string, any>) =>
    request<any>(`/api/tracks/${trackId}/identity`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  mergeTracks: (source_track_id: string, target_track_id: string) =>
    request<any>('/api/tracks/merge', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_track_id, target_track_id }),
    }),
  splitTrack: (trackId: string, split_time: number) =>
    request<any>(`/api/tracks/${trackId}/split`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ split_time }),
    }),
  swapTracks: (trackId: string, other_track_id: string, from_time: number) =>
    request<any>(`/api/tracks/${trackId}/swap`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ other_track_id, from_time }),
    }),
  deleteTrack: (trackId: string) =>
    request<any>(`/api/tracks/${trackId}`, { method: 'DELETE' }),
  importRosterCsv: (gameId: string, teamId: string, file: File) => {
    const fd = new FormData();
    fd.append('game_id', gameId);
    fd.append('team_id', teamId);
    fd.append('file', file);
    return request<any>('/api/rosters/import-csv', { method: 'POST', body: fd });
  },

  // Analytics & Library
  searchLibrary: (params: Record<string, string>) => {
    const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '')).toString();
    return request<any>(`/api/analytics/library${qs ? `?${qs}` : ''}`);
  },
  listTeams: () => request<any[]>('/api/teams'),
  getTeamDna: (teamId: string) => request<any>(`/api/teams/${teamId}/tactical-dna`),
  listTrackedPlayers: () => request<any[]>('/api/analytics/tracked-players'),
  getPlayerProfile: (playerId: string) =>
    request<any>(`/api/players/${encodeURIComponent(playerId)}/tactical-profile`),

  // Local Spatiotemporal ML Engine (Zero-LLM)
  getLocalMlStatus: () => request<any>('/api/local-ml/status'),
  trainLocalMl: () => request<any>('/api/local-ml/train', { method: 'POST' }),
  getLocalMlFeatures: (possessionId: string) => request<any>(`/api/local-ml/features/${possessionId}`),
};
