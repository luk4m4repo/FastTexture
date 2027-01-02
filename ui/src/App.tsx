import { useEffect } from 'react';
import { HashRouter, NavLink, Route, Routes, useLocation } from 'react-router-dom';
import Dashboard from './pages/Dashboard';
import Workbench from './pages/Workbench';
import WebQueue from './pages/WebQueue';
import Settings from './pages/Settings';
import Toasts from './components/Toasts';
import { useStore } from './store';

function HealthDot() {
  const metaError = useStore((s) => s.metaError);
  const health = useStore((s) => s.health);
  const label = metaError
    ? 'Backend unreachable'
    : health
      ? 'Backend connected'
      : 'Checking backend…';
  return (
    <span
      className={`health ${metaError ? 'bad' : health ? 'ok' : 'unknown'}`}
      title={label}
    >
      <span className="health-dot" aria-hidden="true" />
      <span className="health-text">{label}</span>
    </span>
  );
}

function Shell() {
  const location = useLocation();
  const isWorkbench = location.pathname.startsWith('/run/');
  return (
    <div className={`app-shell ${isWorkbench ? 'is-workbench-route' : ''}`}>
      {!isWorkbench && (
        <header className="topbar">
          <NavLink to="/" className="brand" aria-label="FastTexture home">
            <span className="brand-mark" aria-hidden="true">◆</span>
            <span className="brand-name">
              Fast<span className="brand-accent">Texture</span>
            </span>
            <span className="brand-tag">workbench</span>
          </NavLink>

          <nav className="main-nav" aria-label="Primary">
            <NavLink to="/" end className={({ isActive }) => (isActive ? 'is-active' : '')}>
              <span aria-hidden="true">▦</span> Runs
            </NavLink>
            <NavLink to="/queue" className={({ isActive }) => (isActive ? 'is-active' : '')}>
              <span aria-hidden="true">◫</span> Web Queue
            </NavLink>
            <NavLink to="/settings" className={({ isActive }) => (isActive ? 'is-active' : '')}>
              <span aria-hidden="true">⚙</span> Settings
            </NavLink>
          </nav>

          <div className="topbar-right">
            <HealthDot />
          </div>
        </header>
      )}

      <main className="app-main">
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/run/:id" element={<Workbench />} />
          <Route path="/queue" element={<WebQueue />} />
          <Route path="/settings" element={<Settings />} />
          <Route
            path="*"
            element={
              <div className="page">
                <div className="empty-state">
                  <div className="empty-icon" aria-hidden="true">◇</div>
                  <p className="empty-title">Page not found</p>
                  <a className="btn btn-secondary" href="#/">Back to runs</a>
                </div>
              </div>
            }
          />
        </Routes>
      </main>

      <Toasts />
    </div>
  );
}

export default function App() {
  const loadMeta = useStore((s) => s.loadMeta);
  const loadRuns = useStore((s) => s.loadRuns);

  useEffect(() => {
    void loadMeta();
    void loadRuns();
    const t = window.setInterval(() => void loadMeta(), 30000);
    return () => window.clearInterval(t);
  }, [loadMeta, loadRuns]);

  return (
    <HashRouter>
      <Shell />
    </HashRouter>
  );
}
