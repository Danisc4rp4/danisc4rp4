export interface Profile {
  id: number;
  full_name: string;
  headline: string;
  tagline: string;
  bio: string;
  location: string;
  email: string;
  github_url: string;
  linkedin_url: string;
  website_url: string;
  available_for_hire: boolean;
  avatar_initials: string;
  years_experience: string;
}

export interface Experience {
  id: number;
  role: string;
  company: string;
  location: string;
  period: string;
  is_current: boolean;
  summary: string;
  highlights: string[];
  technologies: string[];
  sort_order: number;
}

export interface Project {
  id: number;
  title: string;
  subtitle: string;
  description: string;
  architecture_notes: string;
  repo_url: string;
  live_url: string;
  technologies: string[];
  featured: boolean;
  sort_order: number;
}

export interface SkillItem {
  name: string;
  level: number;
}

export interface SkillGroup {
  id: number;
  category: string;
  icon: string;
  skills: SkillItem[];
  sort_order: number;
}

export interface Education {
  id: number;
  degree: string;
  institution: string;
  period: string;
  details: string;
  badge: string;
  sort_order: number;
}

export interface CVPayload {
  profile: Profile;
  experiences: Experience[];
  projects: Project[];
  skill_groups: SkillGroup[];
  educations: Education[];
  served_by_pod?: string | null;
}

export interface CVPatchEvent {
  section: "profile" | "experiences" | "projects" | "skill_groups" | "educations";
  action: "upsert" | "delete";
  id: number;
  data?: unknown;
  ts: number;
}
