import { BrowserRouter, Link, NavLink, Navigate, Outlet, Route, Routes } from "react-router-dom";
import { ComparePage } from "./pages/ComparePage";
import { ExperimentDetailPage } from "./pages/ExperimentDetailPage";
import { ExperimentsPage } from "./pages/ExperimentsPage";
import { LineagePage } from "./pages/LineagePage";
import { NewExperimentPage } from "./pages/NewExperimentPage";
import { LanguageProvider, useI18n } from "./i18n";

function AppFrame() {
  const { language, setLanguage, t } = useI18n();
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <Link className="brand" to="/experiments" aria-label={t("EvoAgent home")}>
          <span className="brand-mark">E</span>
          <span>
            <strong>EvoAgent</strong>
            <small>{t("Research console")}</small>
          </span>
        </Link>
        <div className="sidebar-label">{t("Workspace")}</div>
        <nav aria-label={t("Primary navigation")} className="main-nav">
          <NavLink to="/experiments" className={({ isActive }) => navClass(isActive)}>
            <span className="nav-icon" aria-hidden="true">▦</span>
            {t("Experiments")}
          </NavLink>
          <NavLink to="/compare" className={({ isActive }) => navClass(isActive)}>
            <span className="nav-icon" aria-hidden="true">⇄</span>
            {t("Compare strategies")}
          </NavLink>
        </nav>
        <div className="sidebar-foot">
          <span className="local-indicator" aria-hidden="true" />
          <span>{t("Local workspace")}</span>
          <small>{t("Interactive DEMO · M5b")}</small>
        </div>
      </aside>
      <div className="main-column">
        <header className="topbar">
          <div className="topbar-context">{t("Evaluation lab")} <span>/</span> {t("Deterministic runs")}</div>
          <div className="topbar-actions">
            <div className="topbar-status"><span className="status-dot" /> {t("API data")}</div>
            <button
              className="language-toggle"
              type="button"
              aria-label={t(language === "en" ? "Switch to Chinese" : "Switch to English")}
              onClick={() => setLanguage(language === "en" ? "zh" : "en")}
            >
              {language === "en" ? "中文" : "English"}
            </button>
          </div>
        </header>
        <main className="page-content">
          <Outlet />
        </main>
        <footer className="app-footer">
          <span>{t("EvoAgent · local-first evaluation")}</span>
          <span>{t("Scores are persisted Gate results. DEMO is synthetic fixture behavior.")}</span>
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
      <LanguageProvider>
        <Routes>
          <Route element={<AppFrame />}>
            <Route path="/" element={<Navigate to="/experiments" replace />} />
            <Route path="/experiments" element={<ExperimentsPage />} />
            <Route path="/experiments/new" element={<NewExperimentPage />} />
            <Route path="/experiments/:experimentId" element={<ExperimentDetailPage />} />
            <Route path="/compare" element={<ComparePage />} />
            <Route path="/lineage/:experimentId" element={<LineagePage />} />
            <Route path="*" element={<Navigate to="/experiments" replace />} />
          </Route>
        </Routes>
      </LanguageProvider>
    </BrowserRouter>
  );
}
