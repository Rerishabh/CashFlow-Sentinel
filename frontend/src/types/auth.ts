export type UserRole = "SUPPORT_AGENT" | "OPS_ADMIN" | "FINANCE_APPROVER";

export interface AuthUser {
  user_id: string;
  full_name: string;
  email: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
  updated_at: string;
  permissions: string[];
}

export interface UserRecord {
  user_id: string;
  full_name: string;
  email: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  expires_at: string;
  user: AuthUser;
}

export interface UserCreatePayload {
  full_name: string;
  email: string;
  password: string;
  role: UserRole;
  is_active: boolean;
}

export interface UserUpdatePayload {
  full_name?: string;
  email?: string;
  role?: UserRole;
  password?: string;
}
