export type VideoStatus = {
  video_id: number;
  filename: string;
  status: "queued" | "processing" | "completed" | "failed" | string;
  duration: number | null;
  error_message: string | null;
  created_at: string;
  indexed_at: string | null;
  progress?: number;
  object_count?: number;
  width?: number | null;
  height?: number | null;
  grayscale?: boolean;
  playable?: boolean;
  index_seconds?: number | null;
  stream_url?: string | null;
  media_token?: string | null;
};

export type Moment = {
  video_id: number;
  start: number;
  end: number;
  start_label: string;
  end_label: string;
  match_time: number;
  score: number;
  relevance: number;
  class_name: string;
  label: string;
  track_ids: number[];
  bounding_box: number[];
  frame_url: string;
  clip_url: string;
};

export type SearchResponse = {
  query: string;
  interpreted_query: string;
  intent: "find" | "count" | "when" | "yesno" | string;
  answer: string;
  distinct_objects: number;
  time_range: (number | null)[];
  results: Moment[];
};

export type TokenResponse = {
  access_token: string;
  refresh_token: string;
  token_type: string;
  user_id: number;
  email: string;
};

const API_URL = (import.meta.env.VITE_API_URL || "http://127.0.0.1:8001").replace(/\/$/, "");

let refreshInFlight: Promise<boolean> | null = null;

function authHeaders(json = true): HeadersInit {
  const token = localStorage.getItem("ivs_token");
  const headers: Record<string, string> = {};
  if (json) headers["Content-Type"] = "application/json";
  if (token) headers.Authorization = `Bearer ${token}`;
  return headers;
}

async function readError(res: Response): Promise<string> {
  try {
    const data = await res.json();
    if (typeof data.detail === "string") return data.detail;
    return JSON.stringify(data.detail ?? data);
  } catch {
    return res.statusText;
  }
}

export function getApiUrl(): string {
  return API_URL;
}

async function tryRefresh(): Promise<boolean> {
  const refresh = localStorage.getItem("ivs_refresh");
  if (!refresh) return false;
  if (!refreshInFlight) {
    refreshInFlight = (async () => {
      try {
        const res = await fetch(`${getApiUrl()}/auth/refresh`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ refresh_token: refresh }),
        });
        if (!res.ok) return false;
        const data: TokenResponse = await res.json();
        localStorage.setItem("ivs_token", data.access_token);
        localStorage.setItem("ivs_refresh", data.refresh_token);
        localStorage.setItem("ivs_email", data.email);
        localStorage.setItem("ivs_user_id", String(data.user_id));
        window.dispatchEvent(new Event("ivs-auth-refresh"));
        return true;
      } catch {
        return false;
      } finally {
        refreshInFlight = null;
      }
    })();
  }
  return refreshInFlight;
}

async function apiFetch(path: string, init: RequestInit, json = true): Promise<Response> {
  const headers = { ...authHeaders(json), ...(init.headers || {}) };
  let res = await fetch(`${getApiUrl()}${path}`, { ...init, headers });
  if (res.status === 401 && !path.startsWith("/auth/")) {
    const ok = await tryRefresh();
    if (ok) {
      const retryHeaders = { ...authHeaders(json), ...(init.headers || {}) };
      res = await fetch(`${getApiUrl()}${path}`, { ...init, headers: retryHeaders });
    }
    if (res.status === 401) {
      for (const key of ["ivs_token", "ivs_refresh", "ivs_email", "ivs_user_id"]) localStorage.removeItem(key);
      window.dispatchEvent(new Event("ivs-auth-refresh"));
    }
  }
  return res;
}

export async function register(email: string, password: string): Promise<TokenResponse> {
  const res = await fetch(`${getApiUrl()}/auth/register`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) throw new Error(await readError(res));
  return res.json();
}

export async function login(email: string, password: string): Promise<TokenResponse> {
  const res = await fetch(`${getApiUrl()}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) throw new Error(await readError(res));
  return res.json();
}

export async function logoutRequest(): Promise<void> {
  const refresh = localStorage.getItem("ivs_refresh");
  if (!refresh) return;
  try {
    await apiFetch("/auth/logout", {
      method: "POST",
      body: JSON.stringify({ refresh_token: refresh }),
    });
  } catch {
    // local logout still proceeds
  }
}

export async function forgotPassword(email: string): Promise<{ ok: boolean; reset_url?: string }> {
  const res = await fetch(`${getApiUrl()}/auth/forgot-password`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email }),
  });
  if (!res.ok) throw new Error(await readError(res));
  return res.json();
}

export async function resetPassword(token: string, password: string): Promise<void> {
  const res = await fetch(`${getApiUrl()}/auth/reset-password`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token, password }),
  });
  if (!res.ok) throw new Error(await readError(res));
}

function sendUpload(file: File, onProgress?: (fraction: number) => void): Promise<XMLHttpRequest> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${getApiUrl()}/videos/upload`);
    const token = localStorage.getItem("ivs_token");
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress?.(event.loaded / event.total);
    };
    xhr.onload = () => resolve(xhr);
    xhr.onerror = () => reject(new Error("Network error during upload. Check your connection and try again."));
    xhr.onabort = () => reject(new Error("Upload cancelled."));
    const form = new FormData();
    form.append("file", file);
    xhr.send(form);
  });
}

function xhrError(xhr: XMLHttpRequest): string {
  try {
    const data = JSON.parse(xhr.responseText);
    if (typeof data.detail === "string") return data.detail;
  } catch {
    // fall through
  }
  return xhr.status === 413 ? "File is too large." : `Upload failed (${xhr.status || "network error"}).`;
}

/** Upload with byte-level progress (fetch cannot report upload progress). */
export async function uploadVideo(
  file: File,
  onProgress?: (fraction: number) => void,
): Promise<{ video_id: number; filename: string; status: string }> {
  let xhr = await sendUpload(file, onProgress);
  if (xhr.status === 401 && (await tryRefresh())) xhr = await sendUpload(file, onProgress);
  if (xhr.status < 200 || xhr.status >= 300) throw new Error(xhrError(xhr));
  return JSON.parse(xhr.responseText);
}

export async function listVideos(): Promise<VideoStatus[]> {
  const res = await apiFetch("/videos/", {}, false);
  if (!res.ok) throw new Error(await readError(res));
  const data = await res.json();
  return data.videos;
}

export async function deleteVideo(videoId: number): Promise<void> {
  const res = await apiFetch(`/videos/${videoId}`, { method: "DELETE" }, false);
  if (!res.ok) throw new Error(await readError(res));
}

export async function reindexVideo(videoId: number): Promise<VideoStatus> {
  const res = await apiFetch(`/videos/${videoId}/index`, { method: "POST" }, false);
  if (!res.ok) throw new Error(await readError(res));
  return res.json();
}

export async function askVideo(query: string, videoId: number): Promise<SearchResponse> {
  const res = await apiFetch("/search", {
    method: "POST",
    body: JSON.stringify({ query, video_id: videoId, top_k: 12 }),
  });
  if (!res.ok) throw new Error(await readError(res));
  return res.json();
}

/** Absolute URL for token-bearing media paths returned by the API. */
export function mediaUrl(path: string | null | undefined): string | undefined {
  return path ? `${getApiUrl()}${path}` : undefined;
}
