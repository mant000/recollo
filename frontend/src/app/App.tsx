import { useEffect, useState } from "react";

import { ApiError } from "../api/client";
import { AppShell } from "../components/AppShell";
import { getInitStatus, getMe, initAdmin, login, logout } from "../features/auth/api";
import type { User } from "../features/auth/types";
import { AIWorkspacePage } from "../pages/AIWorkspacePage";
import { DashboardPage } from "../pages/DashboardPage";
import { FilesPage } from "../pages/FilesPage";
import { InitPage } from "../pages/InitPage";
import { LoginPage } from "../pages/LoginPage";
import { ModelConfigPage } from "../pages/ModelConfigPage";
import { UsersPage } from "../pages/UsersPage";

export function App() {
  const [initialized, setInitialized] = useState<boolean | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [path, setPath] = useState(window.location.pathname);
  const [loading, setLoading] = useState(true);

  function navigate(nextPath: string) {
    window.history.pushState({}, "", nextPath);
    setPath(nextPath);
  }

  useEffect(() => {
    function handlePopState() {
      setPath(window.location.pathname);
    }
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  useEffect(() => {
    if (user && ["/users", "/model"].includes(path) && user.role !== "admin") {
      navigate("/");
    }
  }, [path, user]);

  useEffect(() => {
    async function bootstrap() {
      try {
        const status = await getInitStatus();
        setInitialized(status.initialized);
        if (status.initialized) {
          try {
            const current = await getMe();
            setUser(current.user);
          } catch (err) {
            if (!(err instanceof ApiError && err.status === 401)) {
              throw err;
            }
          }
        }
      } finally {
        setLoading(false);
      }
    }
    bootstrap().catch(() => setLoading(false));
  }, []);

  async function handleInit(payload: { email: string; password: string; display_name: string }) {
    const result = await initAdmin(payload);
    setInitialized(result.initialized);
    setUser(result.user);
    navigate("/");
  }

  async function handleLogin(payload: { email: string; password: string }) {
    const result = await login(payload);
    setUser(result.user);
    navigate("/");
  }

  async function handleLogout() {
    await logout();
    setUser(null);
    navigate("/login");
  }

  if (loading || initialized === null) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-zinc-50 text-zinc-600">
        <span className="text-sm">Loading...</span>
      </main>
    );
  }

  if (!initialized) {
    return <InitPage onSubmit={handleInit} />;
  }

  if (!user) {
    return <LoginPage onSubmit={handleLogin} />;
  }

  const page =
    path === "/users" && user.role === "admin" ? (
      <UsersPage />
    ) : path === "/model" && user.role === "admin" ? (
      <ModelConfigPage />
    ) : path === "/files" ? (
      <FilesPage user={user} />
    ) : path === "/" ? (
      <AIWorkspacePage user={user} />
    ) : (
      <DashboardPage user={user} />
    );

  return (
    <AppShell user={user} path={path} onNavigate={navigate} onLogout={handleLogout}>
      {page}
    </AppShell>
  );
}
