"use client";

import React, { memo, useEffect, useState } from "react";
import { LANG_OPTIONS, LangCode, useI18n } from "@/lib/i18n";
import {
  localizeEducation,
  localizeExperience,
  localizeProfile,
  localizeProject,
  localizeSkillGroup,
} from "@/lib/cvTranslations";
import {
  educationSelectors,
  experienceSelectors,
  projectSelectors,
  skillGroupSelectors,
  useAppSelector,
} from "@/store/cvStore";

function useFrameFlash(frameKey: string): boolean {
  const flashTs = useAppSelector((s) => s.liveSync.frameFlash[frameKey]);
  const [active, setActive] = useState(false);

  useEffect(() => {
    if (!flashTs) return;
    setActive(true);
    const timer = setTimeout(() => setActive(false), 1900);
    return () => clearTimeout(timer);
  }, [flashTs]);

  return active;
}

export const LiveTelemetryBar = memo(function LiveTelemetryBar() {
  const { lang, setLang, t } = useI18n();
  const connected = useAppSelector((s) => s.liveSync.connected);
  const sseApiPod = useAppSelector((s) => s.liveSync.sseApiPod);
  const ssrApiPod = useAppSelector((s) => s.liveSync.ssrApiPod);
  const lastEventLabel = useAppSelector((s) => s.liveSync.lastEventLabel);
  const eventCount = useAppSelector((s) => s.liveSync.eventCount);

  return (
    <header className="topbar no-print">
      <div className="container topbar-inner">
        <div className="telemetry-cluster">
          <span className={`live-pill ${connected ? "online" : "offline"}`}>
            <span className="pulse-dot" />
            {connected ? "SSE LIVE SYNC" : "RECONNECTING"}
          </span>
          <span className="pod-meta" title="Direct K3s Pod Telemetry">
            SSR: <code>{ssrApiPod || "local"}</code>
            {sseApiPod ? (
              <>
                {" · "}Stream: <code>{sseApiPod}</code>
              </>
            ) : null}
          </span>
          {eventCount > 0 && lastEventLabel && (
            <span className="patch-toast" key={eventCount}>
              ⚡ Frame patched: <code>{lastEventLabel}</code>
            </span>
          )}
        </div>

        <nav className="topnav">
          <a href="#skills">{t("nav_stack")}</a>
          <a href="#projects">{t("nav_projects")}</a>
          <a href="#experience">{t("nav_experience")}</a>
          <a href="#education">{t("nav_education")}</a>
          <a
            href="https://monetise.danisc4rp4.com"
            target="_blank"
            rel="noreferrer"
            className="btn-accent"
            title="Live Multi-Asset Lab"
          >
            {t("nav_fx")}
          </a>
          <a
            href="https://grafana.danisc4rp4.com/d/danisc4rp4-visitors"
            target="_blank"
            rel="noreferrer"
            className="btn-metrics"
            title="Live World Map & GDPR-masked Visitors"
          >
            {t("nav_visitors")}
          </a>
          <a
            href="https://grafana.danisc4rp4.com"
            target="_blank"
            rel="noreferrer"
            className="btn-ghost"
            title="Public real-time Prometheus & K3s Cluster Metrics"
          >
            {t("nav_metrics")}
          </a>
          <button
            type="button"
            className="btn-ghost"
            onClick={() => window.print()}
          >
            {t("nav_print")}
          </button>
          <select
            aria-label="Language"
            value={lang}
            onChange={(e) => setLang(e.target.value as LangCode)}
            className="btn-ghost"
            style={{ cursor: "pointer", padding: "0.35rem 0.55rem" }}
          >
            {LANG_OPTIONS.map((opt) => (
              <option key={opt.code} value={opt.code} style={{ background: "#0b1120", color: "#f8fafc" }}>
                {opt.label}
              </option>
            ))}
          </select>
        </nav>
      </div>
    </header>
  );
});

export const ProfileHeroFrame = memo(function ProfileHeroFrame() {
  const { lang, t } = useI18n();
  const rawProfile = useAppSelector((s) => s.profile);
  const flashing = useFrameFlash("profile:1");

  if (!rawProfile) return null;
  const profile = localizeProfile(rawProfile, lang);

  return (
    <section className={`hero-card frame-box ${flashing ? "frame-flashing" : ""}`}>
      {flashing && <span className="frame-sync-tag">LIVE PATCHED</span>}
      <div className="hero-grid">
        <div className="hero-avatar-col">
          <div className="avatar-monogram">{profile.avatar_initials || "DS"}</div>
          <div className="exp-stat">
            <strong>{profile.years_experience}</strong>
            <span>{t("years_exp")}</span>
          </div>
        </div>

        <div className="hero-main">
          <div className="hero-badges">
            {profile.available_for_hire ? (
              <span className="avail-badge open">
                <span className="avail-dot" /> {t("avail_open")}
              </span>
            ) : (
              <span className="avail-badge closed">{t("avail_closed")}</span>
            )}
            {profile.location && (
              <span className="meta-chip">📍 {profile.location}</span>
            )}
          </div>

          <h1 className="hero-name">{profile.full_name}</h1>
          <p className="hero-headline">{profile.headline}</p>
          {profile.tagline && <p className="hero-tagline">{profile.tagline}</p>}
          {profile.bio && <p className="hero-bio">{profile.bio}</p>}

          <div className="hero-actions">
            {profile.github_url && (
              <a
                href={profile.github_url}
                target="_blank"
                rel="noreferrer"
                className="btn-primary"
              >
                {t("btn_github")}
              </a>
            )}
            <a
              href="https://monetise.danisc4rp4.com"
              target="_blank"
              rel="noreferrer"
              className="btn-metrics"
            >
              {t("btn_monetise")}
            </a>
            <a
              href="https://grafana.danisc4rp4.com/d/danisc4rp4-visitors"
              target="_blank"
              rel="noreferrer"
              className="btn-metrics"
            >
              {t("btn_visitors")}
            </a>
            <a
              href="https://grafana.danisc4rp4.com"
              target="_blank"
              rel="noreferrer"
              className="btn-secondary"
            >
              {t("btn_metrics")}
            </a>
            {profile.email && (
              <a href={`mailto:${profile.email}`} className="btn-secondary">
                ✉ {profile.email}
              </a>
            )}
            {profile.linkedin_url && (
              <a
                href={profile.linkedin_url}
                target="_blank"
                rel="noreferrer"
                className="btn-secondary"
              >
                LinkedIn ↗
              </a>
            )}
            {profile.website_url && (
              <a
                href={profile.website_url}
                target="_blank"
                rel="noreferrer"
                className="btn-secondary"
              >
                🌐 {profile.website_url.replace(/^https?:\/\//, "")}
              </a>
            )}
          </div>
        </div>
      </div>
    </section>
  );
});

const SkillGroupCardFrame = memo(function SkillGroupCardFrame({
  id,
}: {
  id: number;
}) {
  const { lang } = useI18n();
  const rawGroup = useAppSelector((s) => skillGroupSelectors.selectById(s, id));
  const flashing = useFrameFlash(`skill_groups:${id}`);

  if (!rawGroup) return null;
  const group = localizeSkillGroup(rawGroup, lang);

  return (
    <div className={`card frame-box ${flashing ? "frame-flashing" : ""}`}>
      {flashing && <span className="frame-sync-tag">LIVE PATCHED</span>}
      <div className="card-header-row">
        <span className="section-icon">◈</span>
        <h3>{group.category}</h3>
      </div>
      <div className="skill-list">
        {group.skills.map((sk) => (
          <div key={sk.name} className="skill-item">
            <div className="skill-label-row">
              <span>{sk.name}</span>
              <span className="skill-pct">{sk.level}%</span>
            </div>
            <div className="skill-bar-track">
              <div
                className="skill-bar-fill"
                style={{ width: `${Math.min(100, Math.max(10, sk.level))}%` }}
              />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
});

export const SkillsMatrixSection = memo(function SkillsMatrixSection() {
  const { t } = useI18n();
  const ids = useAppSelector(skillGroupSelectors.selectIds);

  return (
    <section id="skills" className="cv-section">
      <div className="section-heading">
        <span className="eyebrow">{t("eyebrow_skills")}</span>
        <h2>{t("title_skills")}</h2>
      </div>
      <div className="grid-2">
        {ids.map((id) => (
          <SkillGroupCardFrame key={id} id={id} />
        ))}
      </div>
    </section>
  );
});

const ProjectCardFrame = memo(function ProjectCardFrame({
  id,
}: {
  id: number;
}) {
  const { lang, t } = useI18n();
  const rawProject = useAppSelector((s) => projectSelectors.selectById(s, id));
  const flashing = useFrameFlash(`projects:${id}`);

  if (!rawProject) return null;
  const project = localizeProject(rawProject, lang);

  return (
    <article className={`card project-card frame-box ${flashing ? "frame-flashing" : ""}`}>
      {flashing && <span className="frame-sync-tag">LIVE PATCHED</span>}
      <div className="project-top">
        <div>
          <div className="project-title-row">
            <h3>{project.title}</h3>
            {project.featured && <span className="featured-pill">{t("featured")}</span>}
          </div>
          {project.subtitle && <p className="project-sub">{project.subtitle}</p>}
        </div>
        <div className="project-links">
          {project.repo_url && (
            <a href={project.repo_url} target="_blank" rel="noreferrer">
              {t("code_link")}
            </a>
          )}
          {project.live_url && (
            <a href={project.live_url} target="_blank" rel="noreferrer">
              {t("live_link")}
            </a>
          )}
        </div>
      </div>

      {project.description && <p className="project-desc">{project.description}</p>}

      {project.architecture_notes && (
        <div className="arch-callout">
          <strong>{t("arch_label")}</strong> {project.architecture_notes}
        </div>
      )}

      {project.technologies.length > 0 && (
        <div className="tag-row">
          {project.technologies.map((tech) => (
            <span key={tech} className="tech-tag">
              {tech}
            </span>
          ))}
        </div>
      )}
    </article>
  );
});

export const ProjectsShowcaseSection = memo(function ProjectsShowcaseSection() {
  const { t } = useI18n();
  const ids = useAppSelector(projectSelectors.selectIds);

  return (
    <section id="projects" className="cv-section">
      <div className="section-heading">
        <span className="eyebrow">{t("eyebrow_projects")}</span>
        <h2>{t("title_projects")}</h2>
      </div>
      <div className="stack-list">
        {ids.map((id) => (
          <ProjectCardFrame key={id} id={id} />
        ))}
      </div>
    </section>
  );
});

const ExperienceCardFrame = memo(function ExperienceCardFrame({
  id,
}: {
  id: number;
}) {
  const { lang, t } = useI18n();
  const rawExp = useAppSelector((s) => experienceSelectors.selectById(s, id));
  const flashing = useFrameFlash(`experiences:${id}`);

  if (!rawExp) return null;
  const exp = localizeExperience(rawExp, lang);

  return (
    <article className={`card timeline-card frame-box ${flashing ? "frame-flashing" : ""}`}>
      {flashing && <span className="frame-sync-tag">LIVE PATCHED</span>}
      <div className="timeline-header">
        <div>
          <div className="role-row">
            <h3>{exp.role}</h3>
            {exp.is_current && <span className="current-pill">{t("current")}</span>}
          </div>
          <p className="company-line">
            <strong>{exp.company}</strong>
            {exp.location ? ` · ${exp.location}` : ""}
          </p>
        </div>
        <span className="period-badge">{exp.period}</span>
      </div>

      {exp.summary && <p className="exp-summary">{exp.summary}</p>}

      {exp.highlights.length > 0 && (
        <ul className="highlight-list">
          {exp.highlights.map((h, idx) => (
            <li key={idx}>{h}</li>
          ))}
        </ul>
      )}

      {exp.technologies.length > 0 && (
        <div className="tag-row">
          {exp.technologies.map((t) => (
            <span key={t} className="tech-tag">
              {t}
            </span>
          ))}
        </div>
      )}
    </article>
  );
});

export const ExperienceTimelineSection = memo(
  function ExperienceTimelineSection() {
    const { t } = useI18n();
    const ids = useAppSelector(experienceSelectors.selectIds);

    return (
      <section id="experience" className="cv-section">
        <div className="section-heading">
          <span className="eyebrow">{t("eyebrow_exp")}</span>
          <h2>{t("title_exp")}</h2>
        </div>
        <div className="stack-list">
          {ids.map((id) => (
            <ExperienceCardFrame key={id} id={id} />
          ))}
        </div>
      </section>
    );
  }
);

const EducationCardFrame = memo(function EducationCardFrame({
  id,
}: {
  id: number;
}) {
  const { lang } = useI18n();
  const rawEdu = useAppSelector((s) => educationSelectors.selectById(s, id));
  const flashing = useFrameFlash(`educations:${id}`);

  if (!rawEdu) return null;
  const edu = localizeEducation(rawEdu, lang);

  return (
    <div className={`card frame-box ${flashing ? "frame-flashing" : ""}`}>
      {flashing && <span className="frame-sync-tag">LIVE PATCHED</span>}
      <div className="timeline-header">
        <div>
          <h3>{edu.degree}</h3>
          <p className="company-line">{edu.institution}</p>
        </div>
        <div className="edu-badges">
          {edu.badge && <span className="featured-pill">{edu.badge}</span>}
          {edu.period && <span className="period-badge">{edu.period}</span>}
        </div>
      </div>
      {edu.details && <p className="exp-summary">{edu.details}</p>}
    </div>
  );
});

export const EducationSection = memo(function EducationSection() {
  const { t } = useI18n();
  const ids = useAppSelector(educationSelectors.selectIds);
  if (ids.length === 0) return null;

  return (
    <section id="education" className="cv-section">
      <div className="section-heading">
        <span className="eyebrow">{t("eyebrow_edu")}</span>
        <h2>{t("title_edu")}</h2>
      </div>
      <div className="stack-list">
        {ids.map((id) => (
          <EducationCardFrame key={id} id={id} />
        ))}
      </div>
    </section>
  );
});

export const ArchitectureFooter = memo(function ArchitectureFooter() {
  const { t } = useI18n();
  const webPod = useAppSelector((s) => s.liveSync.webPod);
  const ssrApiPod = useAppSelector((s) => s.liveSync.ssrApiPod);
  const sseApiPod = useAppSelector((s) => s.liveSync.sseApiPod);

  return (
    <footer className="site-footer no-print">
      <div className="container footer-inner">
        <div>
          <strong>{t("footer_title")}</strong>
          <p>{t("footer_desc")}</p>
        </div>
        <div className="footer-pods">
          <span>Web SSR Pod: <code>{webPod || "next-ssr"}</code></span>
          <span>API SSR Pod: <code>{ssrApiPod || "fastapi"}</code></span>
          <span>SSE Stream Pod: <code>{sseApiPod || "connecting..."}</code></span>
        </div>
      </div>
    </footer>
  );
});
