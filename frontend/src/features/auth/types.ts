export type User = {
  id: string;
  email: string;
  display_name: string;
  role: "admin" | "user";
  status: "active" | "disabled";
  last_login_at: string | null;
  created_at: string;
  updated_at: string;
};

export type InitStatus = {
  initialized: boolean;
};

export type LoginResult = {
  user: User;
  expires_at: string;
};

export type UserListResult = {
  items: User[];
  total: number;
};
