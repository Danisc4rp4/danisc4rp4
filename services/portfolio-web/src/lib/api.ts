import type { CVPayload } from "@/types/cv";

const INTERNAL_API_BASE =
  process.env.PORTFOLIO_API_INTERNAL_URL ||
  "http://portfolio-api.danisc4rp4-apps.svc.cluster.local:8000";

export const PUBLIC_API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL || "";

export const FALLBACK_CV: CVPayload = {
  profile: {
    id: 1,
    full_name: "Daniela Scarpa",
    headline: "Site Reliability & Cloud Platform Engineer",
    tagline: "Connecting to portfolio-api microservice...",
    bio: "Waiting for initial PostgreSQL + FastAPI synchronization inside K3s.",
    location: "Europe",
    email: "daniscarpa8593@gmail.com",
    github_url: "https://github.com/Danisc4rp4",
    linkedin_url: "",
    website_url: "https://danisc4rp4.dpdns.org",
    available_for_hire: true,
    avatar_initials: "DS",
    years_experience: "5+",
  },
  experiences: [],
  projects: [],
  skill_groups: [],
  educations: [],
  served_by_pod: "ssr-fallback",
};

export async function fetchSSRPortfolio(): Promise<CVPayload> {
  try {
    const res = await fetch(`${INTERNAL_API_BASE}/api/portfolio/cv`, {
      cache: "no-store",
      signal: AbortSignal.timeout(4000),
    });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }
    return (await res.json()) as CVPayload;
  } catch (err) {
    console.error("[SSR] Direct microservice fetch failed, using fallback:", err);
    return FALLBACK_CV;
  }
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  token?: string
): Promise<T> {
  const headers = new Headers(options.headers || {});
  if (!headers.has("Content-Type") && options.body) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const res = await fetch(`${PUBLIC_API_BASE}${path}`, {
    ...options,
    headers,
  });

  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      // ignore parse errors
    }
    throw new Error(detail);
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}
