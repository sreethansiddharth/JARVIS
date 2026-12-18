import { useCallback, useEffect, useState } from "react";
import Sidebar, { type Page } from "./components/Sidebar";
import { clearToken, getToken } from "./lib/api";
import Brain from "./pages/Brain";
import Study from "./pages/Study";
import ClaudeProjects from "./pages/ClaudeProjects";
import Dashboard from "./pages/Dashboard";
import Crew from "./pages/Crew";
import Factory from "./pages/Factory";
import Login from "./pages/Login";
import Projects from "./pages/Projects";
import Radar from "./pages/Radar";
import Settings from "./pages/Settings";

export default function App() {
  const [authed, setAuthed] = useState<boolean>(() => !!getToken());
  const [page, setPage] = useState<Page>("dashboard");
  const [pending, setPending] = useState(0);
  const [owner, setOwner] = useState("");

  const logout = useCallback(() => {
    clearToken();
    setAuthed(false);
    setPage("dashboard");
  }, []);

  // Any 401 from the API means the stored token is no longer valid.
  useEffect(() => {
    window.addEventListener("jarvis:unauthorized", logout);
    return () => window.removeEventListener("jarvis:unauthorized", logout);
  }, [logout]);

  if (!authed) return <Login onLoggedIn={() => setAuthed(true)} />;
  const home = () => setPage("dashboard");
  const body = (() => {
    switch (page) {
      case "settings":
        return <Settings onBack={home} onLogout={logout} />;
      case "projects":
        return <Projects onBack={home} onLogout={logout} />;
      case "factory":
        return <Factory onBack={home} onLogout={logout} />;
      case "crew":
        return <Crew onBack={home} onLogout={logout} />;
      case "study":
        return <Study onBack={home} onLogout={logout} />;
      case "brain":
        return <Brain onBack={home} onLogout={logout} />;
      case "claude":
        return <ClaudeProjects onBack={home} onLogout={logout} />;
      case "radar":
        return <Radar />;
      default:
        return <Dashboard view={page} onPending={setPending} onName={setOwner} onNavigate={setPage} />;
    }
  })();
  return (
    <div className="flex h-dvh flex-col lg:flex-row">
      <Sidebar page={page} onNavigate={setPage} onLogout={logout} owner={owner} badges={{ dashboard: pending }} />
      <div className="min-h-0 min-w-0 flex-1 overflow-y-auto">{body}</div>
    </div>
  );
}
