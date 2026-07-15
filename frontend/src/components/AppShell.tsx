import type { ReactNode } from "react";

import type { User } from "../features/auth/types";

type AppShellProps = {
  user: User;
  path: string;
  onNavigate: (path: string) => void;
  onLogout: () => void;
  children: ReactNode;
};

export function AppShell({ user, path, onNavigate, onLogout, children }: AppShellProps) {
  const workspace = path === "/";
  return (
    <div className="min-h-screen bg-[#171717] text-zinc-100">
      <header className="border-b border-[#303030] bg-[#1f1f1f]">
        <div className="flex h-12 w-full items-center justify-between px-3">
          <button className="text-left text-sm font-semibold tracking-wide text-zinc-100" onClick={() => onNavigate("/")}>
            recollo
          </button>
          <nav className="flex items-center gap-2 text-sm">
            <button
              className={`px-3 py-1.5 ${path === "/" ? "bg-[#37373d] text-white" : "text-zinc-400 hover:bg-[#2a2a2a] hover:text-zinc-100"}`}
              onClick={() => onNavigate("/")}
            >
              Workspace
            </button>
            <button
              className={`px-3 py-1.5 ${path === "/files" ? "bg-[#37373d] text-white" : "text-zinc-400 hover:bg-[#2a2a2a] hover:text-zinc-100"}`}
              onClick={() => onNavigate("/files")}
            >
              Files
            </button>
            {user.role === "admin" ? (
              <>
                <button
                  className={`px-3 py-1.5 ${path === "/model" ? "bg-[#37373d] text-white" : "text-zinc-400 hover:bg-[#2a2a2a] hover:text-zinc-100"}`}
                  onClick={() => onNavigate("/model")}
                >
                  Model
                </button>
                <button
                  className={`px-3 py-1.5 ${path === "/users" ? "bg-[#37373d] text-white" : "text-zinc-400 hover:bg-[#2a2a2a] hover:text-zinc-100"}`}
                  onClick={() => onNavigate("/users")}
                >
                  Users
                </button>
              </>
            ) : null}
            <span className="hidden text-xs text-zinc-500 sm:inline">{user.email}</span>
            <button className="border border-[#3a3a3a] px-3 py-1.5 text-zinc-300 hover:bg-[#2a2a2a]" onClick={onLogout}>
              Sign out
            </button>
          </nav>
        </div>
      </header>
      <main className={workspace ? "w-full" : "mx-auto w-full max-w-6xl px-4 py-8 text-zinc-950"}>{children}</main>
    </div>
  );
}
