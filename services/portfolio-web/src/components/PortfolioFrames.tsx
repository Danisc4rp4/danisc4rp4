"use client";

import React, { memo, useEffect, useState } from "react";
import Link from "next/link";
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
          <a href="#skills">Stack</a>
          <a href="#projects">Projects</a>
          <a href="#experience">Experience</a>
          <a href="#education">Education</a>
          <a
            href="https://monetise.danisc4rp4.com"
            target="_blank"
            rel="noreferrer"
            className="btn-accent"
            title="Live FX Multi-Currency Quant Engine"
          >
            💱 FX Lab ↗
          </a>
          <a
            href="https://grafana.danisc4rp4.com/d/danisc4rp4-visitors"
            target="_blank"
            rel="noreferrer"
            className="btn-metrics"
            title="Live World Map & GDPR-masked Visitors"
          >
            🌍 Visitors Map ↗
          </a>
          <a
            href="https://grafana.danisc4rp4.com"
            target="_blank"
            rel="noreferrer"
            className="btn-ghost"
            title="Public real-time Prometheus & K3s Cluster Metrics"
          >
            📊 K3s Metrics ↗
          </a>
          <button
            type="button"
            className="btn-ghost"
            onClick={() => window.print()}
          >
            Print / PDF
          </button>
          <Link href="/admin" className="btn-accent">
            Admin Studio
          </Link>
        </nav>
      </div>
    </header>
  );
});

export const ProfileHeroFrame = memo(function ProfileHeroFrame() {
  const profile = useAppSelector((s) => s.profile);
  const flashing = useFrameFlash("profile:1");

  if (!profile) return null;

  return (
    <section className={`hero-card frame-box ${flashing ? "frame-flashing" : ""}`}>
      {flashing && <span className="frame-sync-tag">LIVE PATCHED</span>}
      <div className="hero-grid">
        <div className="hero-avatar-col">
          <div className="avatar-monogram">{profile.avatar_initials || "DS"}</div>
          <div className="exp-stat">
            <strong>{profile.years_experience}</strong>
            <span>Years Exp.</span>
          </div>
        </div>

        <div className="hero-main">
          <div className="hero-badges">
            {profile.available_for_hire ? (
              <span className="avail-badge open">
                <span className="avail-dot" /> Open to SRE / Platform Opportunities
              </span>
            ) : (
              <span className="avail-badge closed">Currently Engaged</span>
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
                GitHub Profile ↗
              </a>
            )}
            <a
              href="https://monetise.danisc4rp4.com"
              target="_blank"
              rel="noreferrer"
              className="btn-metrics"
            >
              💱 Monetise FX Lab ↗
            </a>
            <a
              href="https://grafana.danisc4rp4.com/d/danisc4rp4-visitors"
              target="_blank"
              rel="noreferrer"
              className="btn-metrics"
            >
              🌍 Live Visitors Map ↗
            </a>
            <a
              href="https://grafana.danisc4rp4.com"
              target="_blank"
              rel="noreferrer"
              className="btn-secondary"
            >
              📊 K3s Metrics ↗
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
  const group = useAppSelector((s) => skillGroupSelectors.selectById(s, id));
  const flashing = useFrameFlash(`skill_groups:${id}`);

  if (!group) return null;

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
  const ids = useAppSelector(skillGroupSelectors.selectIds);

  return (
    <section id="skills" className="cv-section">
      <div className="section-heading">
        <span className="eyebrow">CORE COMPETENCIES</span>
        <h2>Technical Stack &amp; Engineering Matrix</h2>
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
  const project = useAppSelector((s) => projectSelectors.selectById(s, id));
  const flashing = useFrameFlash(`projects:${id}`);

  if (!project) return null;

  return (
    <article className={`card project-card frame-box ${flashing ? "frame-flashing" : ""}`}>
      {flashing && <span className="frame-sync-tag">LIVE PATCHED</span>}
      <div className="project-top">
        <div>
          <div className="project-title-row">
            <h3>{project.title}</h3>
            {project.featured && <span className="featured-pill">FEATURED</span>}
          </div>
          {project.subtitle && <p className="project-sub">{project.subtitle}</p>}
        </div>
        <div className="project-links">
          {project.repo_url && (
            <a href={project.repo_url} target="_blank" rel="noreferrer">
              Code ↗
            </a>
          )}
          {project.live_url && (
            <a href={project.live_url} target="_blank" rel="noreferrer">
              Live ↗
            </a>
          )}
        </div>
      </div>

      {project.description && <p className="project-desc">{project.description}</p>}

      {project.architecture_notes && (
        <div className="arch-callout">
          <strong>Architecture:</strong> {project.architecture_notes}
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
  const ids = useAppSelector(projectSelectors.selectIds);

  return (
    <section id="projects" className="cv-section">
      <div className="section-heading">
        <span className="eyebrow">OPEN SOURCE &amp; ARCHITECTURE</span>
        <h2>Featured Infrastructure &amp; Platform Projects</h2>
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
  const exp = useAppSelector((s) => experienceSelectors.selectById(s, id));
  const flashing = useFrameFlash(`experiences:${id}`);

  if (!exp) return null;

  return (
    <article className={`card timeline-card frame-box ${flashing ? "frame-flashing" : ""}`}>
      {flashing && <span className="frame-sync-tag">LIVE PATCHED</span>}
      <div className="timeline-header">
        <div>
          <div className="role-row">
            <h3>{exp.role}</h3>
            {exp.is_current && <span className="current-pill">CURRENT</span>}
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
    const ids = useAppSelector(experienceSelectors.selectIds);

    return (
      <section id="experience" className="cv-section">
        <div className="section-heading">
          <span className="eyebrow">CAREER TRACK</span>
          <h2>Professional Experience</h2>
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
  const edu = useAppSelector((s) => educationSelectors.selectById(s, id));
  const flashing = useFrameFlash(`educations:${id}`);

  if (!edu) return null;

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
  const ids = useAppSelector(educationSelectors.selectIds);
  if (ids.length === 0) return null;

  return (
    <section id="education" className="cv-section">
      <div className="section-heading">
        <span className="eyebrow">CREDENTIALS &amp; FOCUS</span>
        <h2>Education &amp; Specializations</h2>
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
  const webPod = useAppSelector((s) => s.liveSync.webPod);
  const ssrApiPod = useAppSelector((s) => s.liveSync.ssrApiPod);
  const sseApiPod = useAppSelector((s) => s.liveSync.sseApiPod);

  return (
    <footer className="site-footer no-print">
      <div className="container footer-inner">
        <div>
          <strong>danisc4rp4 K3s Cloud-Native Portfolio</strong>
          <p>
            Direct SSR via Kubernetes DNS · Zero-middleware L7 Traefik routing ·
            PostgreSQL <code>LISTEN/NOTIFY</code> → FastAPI SSE → Redux granular
            entity frames.
          </p>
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
