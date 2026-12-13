import { getJson, postJson } from "./apiClient";
import type { AuthUser, LoginResponse } from "../types/auth";

export function loginWithCredentials(
  email: string,
  password: string,
): Promise<LoginResponse> {
  return postJson<LoginResponse>(
    "/api/v1/auth/login",
    { email, password },
    undefined,
    true,
  );
}

export function fetchCurrentUser(signal?: AbortSignal): Promise<AuthUser> {
  return getJson<AuthUser>("/api/v1/auth/me", undefined, signal);
}

export function logoutSession(): Promise<{ message: string }> {
  return postJson<{ message: string }>("/api/v1/auth/logout", {}, undefined, true);
}
