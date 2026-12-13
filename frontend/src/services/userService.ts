import { getJson, patchJson, postJson } from "./apiClient";
import type { PaginatedResponse } from "../types/financial";
import type {
  UserCreatePayload,
  UserRecord,
  UserUpdatePayload,
} from "../types/auth";

export function fetchUsers(
  params?: { page?: number; page_size?: number; role?: string; is_active?: boolean },
  signal?: AbortSignal,
): Promise<PaginatedResponse<UserRecord>> {
  return getJson<PaginatedResponse<UserRecord>>(
    "/api/v1/users",
    params ? { ...params } : undefined,
    signal,
  );
}

export function createUserAccount(payload: UserCreatePayload): Promise<UserRecord> {
  return postJson<UserRecord>("/api/v1/users", payload);
}

export function updateUserAccount(
  userId: string,
  payload: UserUpdatePayload,
): Promise<UserRecord> {
  return patchJson<UserRecord>(`/api/v1/users/${userId}`, payload);
}

export function updateUserStatus(
  userId: string,
  isActive: boolean,
): Promise<UserRecord> {
  return patchJson<UserRecord>(`/api/v1/users/${userId}/status`, {
    is_active: isActive,
  });
}
