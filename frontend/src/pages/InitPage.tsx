import { FormEvent, useState } from "react";

type InitPageProps = {
  onSubmit: (payload: { email: string; password: string; display_name: string }) => Promise<void>;
};

export function InitPage({ onSubmit }: InitPageProps) {
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError("");
    try {
      await onSubmit({ email, password, display_name: displayName });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Initialization failed");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-zinc-50 px-4 py-10 text-zinc-950">
      <form className="w-full max-w-md rounded-md border border-zinc-200 bg-white p-6 shadow-sm" onSubmit={handleSubmit}>
        <div className="mb-6">
          <p className="text-sm font-medium text-teal-700">Recollo</p>
          <h1 className="mt-2 text-2xl font-semibold">Create admin</h1>
        </div>
        <label className="block text-sm font-medium text-zinc-700">
          Email
          <input className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2" value={email} onChange={(event) => setEmail(event.target.value)} />
        </label>
        <label className="mt-4 block text-sm font-medium text-zinc-700">
          Display name
          <input className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2" value={displayName} onChange={(event) => setDisplayName(event.target.value)} />
        </label>
        <label className="mt-4 block text-sm font-medium text-zinc-700">
          Password
          <input className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2" type="password" value={password} onChange={(event) => setPassword(event.target.value)} />
        </label>
        {error ? <p className="mt-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p> : null}
        <button className="mt-6 w-full rounded-md bg-zinc-900 px-4 py-2 font-medium text-white disabled:opacity-60" disabled={submitting}>
          {submitting ? "Creating..." : "Create"}
        </button>
      </form>
    </main>
  );
}
