import { BrowserRouter, Link, NavLink, Navigate, Outlet, Route, Routes } from "react-router-dom";
import { ComparePage } from "./pages/ComparePage";
import { ExperimentDetailPage } from "./pages/ExperimentDetailPage";
import { ExperimentsPage } from "./pages/ExperimentsPage";
import { LineagePage } from "./pages/LineagePage";

function AppFrame() {
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <Link className="brand" to="/experiments" aria-label="EvoAgent home">
          <span className="brand-mark">E</span>
          <span>
            <strong>EvoAgent</strong>
            <small>Research console</small>
          </span>
        </Link>
        <div className="sidebar-label">Workspace</div>
        <nav aria-label="Primary navigation" className="main-nav">
          <NavLink to="/experiments" className={({ isActive }) => navClass(isActive)}>
            <span className="nav-icon" aria-hidden="true">▦</span>
            Experiments
          </NavLink>
          <NavLink to="/compare" className={({ isActive }) => navClass(isActive)}>
            <span className="nav-icon" aria-hidden="true">⇄</span>
            Compare strategies
          </NavLink>
        </nav>
        <div className="sidebar-foot">
          <span className="local-indicator" aria-hidden="true" />
          <span>Local workspace</span>
          <small>Read-only dashboard · M5a</small>
        </div>
      </aside>
      <div className="main-column">
        <header className="topbar">
          <div className="topbar-context">Evaluation lab <span>/</span> Deterministic runs</div>
          <div className="topbar-status"><span className="status-dot" /> API data</div>
        </header>
        <main className="page-content">
          <Outlet />
        </main>
        <footer className="app-footer">
          <span>EvoAgent · local-first evaluation</span>
          <span>Scores are persisted Gate results. DEMO is synthetic fixture behavior.</span>
        </footer>
      </div>
    </div>
  );
}

function navClass(isActive: boolean) {
  return isActive ? "nav-link nav-link-active" : "nav-link";
}

export function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<AppFrame />}>
          <Route path="/" element={<Navigate to="/experiments" replace />} />
          <Route path="/experiments" element={<ExperimentsPage />} />
          <Route path="/experiments/:experimentId" element={<ExperimentDetailPage />} />
          <Route path="/compare" element={<ComparePage />} />
          <Route path="/lineage/:experimentId" element={<LineagePage />} />
          <Route path="*" element={<Navigate to="/experiments" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
