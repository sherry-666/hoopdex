import React from 'react';
import { BrowserRouter, NavLink, Route, Routes } from 'react-router-dom';
import { Activity, BookOpen, Globe, LayoutDashboard, Shield, User } from 'lucide-react';
import { t } from './i18n';
import { DashboardPage } from './pages/DashboardPage';
import { LibraryPage } from './pages/LibraryPage';
import { PlayerProfilePage } from './pages/PlayerProfilePage';
import { TeamDnaPage } from './pages/TeamDnaPage';
import { WorkspacePage } from './pages/WorkspacePage';
import { useLabStore } from './store';

export const App: React.FC = () => {
  const { lang, setLang } = useLabStore();

  const navClass = ({ isActive }: { isActive: boolean }) =>
    `flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
      isActive ? 'bg-blue-600 text-white' : 'text-slate-300 hover:bg-slate-800 hover:text-white'
    }`;

  return (
    <BrowserRouter>
      <div className="flex min-h-screen flex-col bg-[#090d16] text-slate-100">
        {/* Top Navigation Bar */}
        <header className="sticky top-0 z-40 flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-[#0b101d]/95 px-4 py-2.5 backdrop-blur">
          <div className="flex items-center gap-3">
            <NavLink to="/" className="flex items-center gap-2">
              <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-gradient-to-br from-blue-500 to-amber-500 text-xs font-black text-white">
                HT
              </span>
              <div>
                <div className="text-sm font-bold leading-none text-white">{t(lang, 'brand')}</div>
                <div className="text-[10px] text-slate-400">Independent Tactical Reconstruction</div>
              </div>
            </NavLink>
          </div>

          <nav className="flex flex-wrap items-center gap-1">
            <NavLink to="/" end className={navClass}>
              <LayoutDashboard className="h-3.5 w-3.5" /> {t(lang, 'nav_dashboard')}
            </NavLink>
            <NavLink to="/library" className={navClass}>
              <BookOpen className="h-3.5 w-3.5" /> {t(lang, 'nav_library')}
            </NavLink>
            <NavLink to="/team-dna" className={navClass}>
              <Shield className="h-3.5 w-3.5" /> {t(lang, 'nav_team_dna')}
            </NavLink>
            <NavLink to="/player-profile" className={navClass}>
              <User className="h-3.5 w-3.5" /> {t(lang, 'nav_player_profile')}
            </NavLink>
            <button
              onClick={() => setLang(lang === 'zh' ? 'en' : 'zh')}
              className="ml-2 flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
              title="切换中英文 / Toggle Language"
            >
              <Globe className="h-3.5 w-3.5" /> {lang === 'zh' ? '中文 / EN' : 'EN / 中文'}
            </button>
          </nav>
        </header>

        <main className="flex-1">
          <Routes>
            <Route path="/" element={<DashboardPage />} />
            <Route path="/workspace/:videoId" element={<WorkspacePage />} />
            <Route path="/library" element={<LibraryPage />} />
            <Route path="/team-dna" element={<TeamDnaPage />} />
            <Route path="/player-profile" element={<PlayerProfilePage />} />
            <Route
              path="*"
              element={
                <div className="flex flex-col items-center justify-center gap-2 p-16 text-slate-400">
                  <Activity className="h-8 w-8 text-blue-500" />
                  <p>Page not found</p>
                </div>
              }
            />
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  );
};
export default App;
