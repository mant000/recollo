import type { User } from "../features/auth/types";

type DashboardPageProps = {
  user: User;
};

export function DashboardPage({ user }: DashboardPageProps) {
  return (
    <section>
      <h1 className="text-2xl font-semibold">Home</h1>
      <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-md border border-zinc-200 bg-white p-4">
          <p className="text-sm text-zinc-500">Account</p>
          <p className="mt-2 font-medium">{user.display_name}</p>
        </div>
        <div className="rounded-md border border-zinc-200 bg-white p-4">
          <p className="text-sm text-zinc-500">Role</p>
          <p className="mt-2 font-medium">{user.role}</p>
        </div>
        <div className="rounded-md border border-zinc-200 bg-white p-4">
          <p className="text-sm text-zinc-500">Status</p>
          <p className="mt-2 font-medium">{user.status}</p>
        </div>
        <div className="rounded-md border border-zinc-200 bg-white p-4">
          <p className="text-sm text-zinc-500">Files</p>
          <p className="mt-2 font-medium">Hosted storage is available</p>
        </div>
      </div>
    </section>
  );
}
