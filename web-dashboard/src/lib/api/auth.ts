import { apiFetch, clearAuthTokens, getAccessToken, setAuthTokens } from "./client";

export interface AuthUser {
  id: number;
  email: string;
  full_name: string | null;
  is_active: boolean;
  role: string | null;
  substation_id?: number | null;
  permissions: string[];
}

export interface UserSummary {
  id: number;
  email: string;
  full_name: string | null;
  role: string | null;
  substation_id?: number | null;
  is_active: boolean;
}

interface TokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
}

/** Authenticate against the backend and persist the issued JWT pair. */
export async function login(
  email: string,
  password: string
): Promise<AuthUser> {
  const tokens = await apiFetch<TokenResponse>("/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
  setAuthTokens(tokens.access_token, tokens.refresh_token);
  return getCurrentUser();
}

/** Create an account on the backend, then sign the new user in. */
export async function register(input: {
  email: string;
  password: string;
  full_name: string;
  role_name: string;
}): Promise<AuthUser> {
  await apiFetch<AuthUser>("/auth/register", {
    method: "POST",
    body: JSON.stringify(input),
  });
  return login(input.email, input.password);
}

/** Retrieve the profile of the currently authenticated user. */
export async function getCurrentUser(): Promise<AuthUser> {
  return apiFetch<AuthUser>("/auth/me");
}

/** Retrieve active users (Admins & Engineers) for technician dispatch & audit filtering. */
export async function fetchUsers(role?: string): Promise<UserSummary[]> {
  const qs = role ? `?role=${encodeURIComponent(role)}` : "";
  return apiFetch<UserSummary[]>(`/auth/users${qs}`);
}

/** Revoke current access token on the backend and clear the local session. */
export function logout(): void {
  const token = getAccessToken();
  if (token && typeof window !== "undefined") {
    const baseUrl = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
    void fetch(`${baseUrl}/auth/logout`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }).catch(() => {});
  }
  clearAuthTokens();
}
