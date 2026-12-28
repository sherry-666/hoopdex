import { create } from 'zustand';
import type { CourtTheme, EditorTool, Lang, OverlayOptions } from './types';

interface LabState {
  lang: Lang;
  setLang: (lang: Lang) => void;
  courtTheme: CourtTheme;
  setCourtTheme: (theme: CourtTheme) => void;
  halfCourt: boolean;
  setHalfCourt: (v: boolean) => void;
  normalizeRight: boolean;
  setNormalizeRight: (v: boolean) => void;
  selectedTrackId: string | null;
  setSelectedTrackId: (id: string | null) => void;
  highlightedTrackIds: string[];
  setHighlightedTrackIds: (ids: string[]) => void;
  editorTool: EditorTool;
  setEditorTool: (tool: EditorTool) => void;
  overlays: OverlayOptions;
  setOverlay: <K extends keyof OverlayOptions>(key: K, value: OverlayOptions[K]) => void;
}

export const useLabStore = create<LabState>((set) => ({
  lang: 'zh',
  setLang: (lang) => set({ lang }),
  courtTheme: 'dark',
  setCourtTheme: (courtTheme) => set({ courtTheme }),
  halfCourt: false,
  setHalfCourt: (halfCourt) => set({ halfCourt }),
  normalizeRight: false,
  setNormalizeRight: (normalizeRight) => set({ normalizeRight }),
  selectedTrackId: null,
  setSelectedTrackId: (selectedTrackId) => set({ selectedTrackId }),
  highlightedTrackIds: [],
  setHighlightedTrackIds: (highlightedTrackIds) => set({ highlightedTrackIds }),
  editorTool: 'select',
  setEditorTool: (editorTool) => set({ editorTool }),
  overlays: {
    showNames: true,
    showNumbers: true,
    trailMode: '3s',
    showBallPath: true,
    showPassPaths: true,
    showShotPaths: true,
    showScreens: true,
    showMatchups: false,
    showHelpVectors: false,
    showOpenShooters: false,
    showSpacing: false,
    showSpacingHull: false,
    showDefCoverageEstimate: false,
    showCameraFrustum: false,
  },
  setOverlay: (key, value) =>
    set((s) => ({ overlays: { ...s.overlays, [key]: value } })),
}));
