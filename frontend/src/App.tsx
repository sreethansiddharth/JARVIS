import { useEffect, useState } from "react";
import { clearToken, getToken } from "./lib/api";
import Brain from "./pages/Brain";
import Study from "./pages/Study";
import ClaudeProjects from "./pages/ClaudeProjects";
import Dashboard from "./pages/Dashboard";
import Crew from "./pages/Crew";
import Factory from "./pages/Factory";
import Login from "./pages/Login";
import Projects from "./pages/Projects";
import Settings from "./pages/Settings";

export default function App() {
  const [authed, setAuthed] = useState<boolean>(() => !!getToken());
  const [page, setPage] = useState<"dashboard" | "settings" | "projects" | "factory" | "crew" | "claude" | "brain" | "study">("dashboard");

  const logout = () => {
    clearToken();
    setAuthed(false);
    setPage("dashboard");
  };

  // Any 401 from the API means the stored token is no longer valid.
  useEffect(() => {
    window.addEventListener("jarvis:unauthorized", logout);
    return () => window.removeEventListener("jarvis:unauthorized", logout);
  }, []);

  if (!authed) return <Login onLoggedIn={() => setAuthed(true)} />;
  if (page === "settings") return <Settings onBack={() => setPage("dashboard")} onLogout={logout} />;
  if (page === "projects") return <Projects onBack={() => setPage("dashboard")} onLogout={logout} />;
  if (page === "factory") return <Factory onBack={() => setPage("dashboard")} onLogout={logout} />;
  if (page === "crew") return <Crew onBack={() => setPage("dashboard")} onLogout={logout} />;
  if (page === "study") return <Study onBack={() => setPage("dashboard")} onLogout={logout} />;
  if (page === "brain") return <Brain onBack={() => setPage("dashboard")} onLogout={logout} />;
  if (page === "claude") return <ClaudeProjects onBack={() => setPage("dashboard")} onLogout={logout} />;
  return (
    <Dashboard
      onSettings={() => setPage("settings")}
      onProjects={() => setPage("projects")}
      onFactory={() => setPage("factory")}
      onCrew={() => setPage("crew")}
      onClaude={() => setPage("claude")}
      onBrain={() => setPage("brain")}
      onStudy={() => setPage("study")}
      onLogout={logout}
    />
  );
}
