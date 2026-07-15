import { apiRequest } from "../../api/client";
import type { InitStatus, LoginResult, User, UserListResult } from "./types";

export function getInitStatus() {
  return apiRequest<InitStatus>("/auth/init-status");
}

export function initAdmin(payload: { email: string; password: string; display_name: string }) {
  return apiRequest<{ user: User; initialized: boolean }>("/auth/init", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function login(payload: { email: string; password: string }) {
  return apiRequest<LoginResult>("/auth/login", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function logout() {
  return apiRequest<{ logged_out: boolean }>("/auth/logout", { method: "POST" });
}

export function getMe() {
  return apiRequest<{ user: User }>("/auth/me");
}

export function listUsers() {
  return apiRequest<UserListResult>("/users");
}

export function createUser(payload: {
  email: string;
  password: string;
  display_name: string;
  role: "admin" | "user";
}) {
  return apiRequest<{ user: User }>("/users", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateUser(userId: string, payload: Partial<Pick<User, "display_name" | "role" | "status">>) {
  return apiRequest<{ user: User }>(`/users/${userId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function resetPassword(userId: string, new_password: string) {
  return apiRequest<{ updated: boolean }>(`/users/${userId}/reset-password`, {
    method: "POST",
    body: JSON.stringify({ new_password }),
  });
}
