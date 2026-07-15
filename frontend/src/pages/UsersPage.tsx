import { FormEvent, useEffect, useState } from "react";

import { createUser, listUsers, resetPassword, updateUser } from "../features/auth/api";
import type { User } from "../features/auth/types";

export function UsersPage() {
  const [users, setUsers] = useState<User[]>([]);
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<"admin" | "user">("user");
  const [resetValues, setResetValues] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  async function refresh() {
    setLoading(true);
    const result = await listUsers();
    setUsers(result.items);
    setLoading(false);
  }

  useEffect(() => {
    refresh().catch((err) => {
      setError(err instanceof Error ? err.message : "Failed to load users");
      setLoading(false);
    });
  }, []);

  async function handleCreate(event: FormEvent) {
    event.preventDefault();
    setError("");
    try {
      await createUser({ email, password, display_name: displayName, role });
      setEmail("");
      setDisplayName("");
      setPassword("");
      setRole("user");
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create user");
    }
  }

  async function setStatus(user: User, status: "active" | "disabled") {
    setError("");
    try {
      await updateUser(user.id, { status });
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update user");
    }
  }

  async function handleReset(user: User) {
    const newPassword = resetValues[user.id] ?? "";
    setError("");
    try {
      await resetPassword(user.id, newPassword);
      setResetValues((current) => ({ ...current, [user.id]: "" }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to reset password");
    }
  }

  return (
    <section>
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <h1 className="text-2xl font-semibold">Users</h1>
      </div>
      {error ? <p className="mt-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p> : null}
      <form className="mt-6 grid gap-3 rounded-md border border-zinc-200 bg-white p-4 lg:grid-cols-[1fr_1fr_1fr_140px_auto]" onSubmit={handleCreate}>
        <input className="rounded-md border border-zinc-300 px-3 py-2" placeholder="Email" value={email} onChange={(event) => setEmail(event.target.value)} />
        <input className="rounded-md border border-zinc-300 px-3 py-2" placeholder="Display name" value={displayName} onChange={(event) => setDisplayName(event.target.value)} />
        <input className="rounded-md border border-zinc-300 px-3 py-2" placeholder="Password" type="password" value={password} onChange={(event) => setPassword(event.target.value)} />
        <select className="rounded-md border border-zinc-300 px-3 py-2" value={role} onChange={(event) => setRole(event.target.value as "admin" | "user")}>
          <option value="user">user</option>
          <option value="admin">admin</option>
        </select>
        <button className="rounded-md bg-zinc-900 px-4 py-2 font-medium text-white">Create</button>
      </form>
      <div className="mt-6 overflow-x-auto rounded-md border border-zinc-200 bg-white">
        <table className="w-full min-w-[760px] border-collapse text-left text-sm">
          <thead className="border-b border-zinc-200 bg-zinc-50 text-zinc-600">
            <tr>
              <th className="px-4 py-3 font-medium">Email</th>
              <th className="px-4 py-3 font-medium">Name</th>
              <th className="px-4 py-3 font-medium">Role</th>
              <th className="px-4 py-3 font-medium">Status</th>
              <th className="px-4 py-3 font-medium">Reset password</th>
              <th className="px-4 py-3 font-medium">Action</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td className="px-4 py-4 text-zinc-500" colSpan={6}>
                  Loading...
                </td>
              </tr>
            ) : (
              users.map((user) => (
                <tr className="border-b border-zinc-100 last:border-0" key={user.id}>
                  <td className="px-4 py-3 font-medium">{user.email}</td>
                  <td className="px-4 py-3">{user.display_name}</td>
                  <td className="px-4 py-3">{user.role}</td>
                  <td className="px-4 py-3">{user.status}</td>
                  <td className="px-4 py-3">
                    <div className="flex gap-2">
                      <input
                        className="w-36 rounded-md border border-zinc-300 px-2 py-1"
                        type="password"
                        value={resetValues[user.id] ?? ""}
                        onChange={(event) => setResetValues((current) => ({ ...current, [user.id]: event.target.value }))}
                      />
                      <button className="rounded-md border border-zinc-300 px-3 py-1" type="button" onClick={() => handleReset(user)}>
                        Save
                      </button>
                    </div>
                  </td>
                  <td className="px-4 py-3">
                    {user.status === "active" ? (
                      <button className="rounded-md border border-zinc-300 px-3 py-1" type="button" onClick={() => setStatus(user, "disabled")}>
                        Disable
                      </button>
                    ) : (
                      <button className="rounded-md border border-zinc-300 px-3 py-1" type="button" onClick={() => setStatus(user, "active")}>
                        Enable
                      </button>
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
