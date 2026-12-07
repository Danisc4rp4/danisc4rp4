"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { apiRequest } from "@/lib/api";
import {
  educationSelectors,
  experienceSelectors,
  projectSelectors,
  skillGroupSelectors,
  useAppSelector,
} from "@/store/cvStore";
import type {
  Education,
  Experience,
  Profile,
  Project,
  SkillGroup,
  SkillItem,
} from "@/types/cv";

type TabKey = "profile" | "experiences" | "projects" | "skills" | "educations";

export function AdminStudio() {
  const [token, setToken] = useState("");
  const [inputToken, setInputToken] = useState("");
  const [authError, setAuthError] = useState<string | null>(null);
  const [verifying, setVerifying] = useState(false);
  const [activeTab, setActiveTab] = useState<TabKey>("profile");
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const connected = useAppSelector((s) => s.liveSync.connected);
  const profile = useAppSelector((s) => s.profile);
  const experiences = useAppSelector(experienceSelectors.selectAll);
  const projects = useAppSelector(projectSelectors.selectAll);
  const skillGroups = useAppSelector(skillGroupSelectors.selectAll);
  const educations = useAppSelector(educationSelectors.selectAll);

  useEffect(() => {
    const saved = sessionStorage.getItem("danisc4rp4_admin_token");
    if (saved) {
      setToken(saved);
    }
  }, []);

  const flashSuccess = (msg: string) => {
    setErrorMsg(null);
    setStatusMsg(msg);
    setTimeout(() => setStatusMsg(null), 3200);
  };

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setVerifying(true);
    setAuthError(null);
    try {
      await apiRequest("/api/portfolio/auth/verify", { method: "POST" }, inputToken.trim());
      sessionStorage.setItem("danisc4rp4_admin_token", inputToken.trim());
      setToken(inputToken.trim());
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setVerifying(false);
    }
  };

  const handleLogout = () => {
    sessionStorage.removeItem("danisc4rp4_admin_token");
    setToken("");
    setInputToken("");
  };

  if (!token) {
    return (
      <div className="admin-auth-wrap">
        <form className="card admin-auth-card" onSubmit={handleLogin}>
          <span className="eyebrow">ZERO-MIDDLEWARE DIRECT API</span>
          <h1>Portfolio Admin Studio</h1>
          <p className="muted">
            Inserisci l&apos;<code>ADMIN_TOKEN</code> configurato nel Secret Kubernetes
            di <code>portfolio-api</code> per modificare il CV in tempo reale.
          </p>

          <label className="field-label">
            Admin Bearer Token
            <input
              type="password"
              className="input"
              placeholder="Paste SOPS / Keychain ADMIN_TOKEN"
              value={inputToken}
              onChange={(e) => setInputToken(e.target.value)}
              required
            />
          </label>

          {authError && <div className="alert-error">{authError}</div>}

          <div className="auth-actions">
            <button type="submit" className="btn-primary" disabled={verifying}>
              {verifying ? "Verifica in corso..." : "Accedi ad Admin Studio"}
            </button>
            <Link href="/" className="btn-secondary">
              ← Torna al CV
            </Link>
          </div>
        </form>
      </div>
    );
  }

  return (
    <div className="admin-page">
      <header className="topbar">
        <div className="container topbar-inner">
          <div className="telemetry-cluster">
            <span className={`live-pill ${connected ? "online" : "offline"}`}>
              <span className="pulse-dot" />
              {connected ? "POSTGRES → SSE ACTIVE" : "RECONNECTING"}
            </span>
            <strong>Admin Studio</strong>
          </div>
          <div className="topnav">
            <Link href="/" target="_blank" className="btn-secondary">
              Apri CV Live in nuova tab ↗
            </Link>
            <Link href="/" className="btn-ghost">
              ← Vista CV
            </Link>
            <button type="button" className="btn-ghost" onClick={handleLogout}>
              Esci
            </button>
          </div>
        </div>
      </header>

      <main className="container admin-main">
        {statusMsg && <div className="alert-success">✓ {statusMsg}</div>}
        {errorMsg && <div className="alert-error">⚠ {errorMsg}</div>}

        <div className="tabs-bar">
          {(
            [
              ["profile", "Profilo"],
              ["experiences", `Esperienze (${experiences.length})`],
              ["projects", `Progetti (${projects.length})`],
              ["skills", `Competenze (${skillGroups.length})`],
              ["educations", `Formazione (${educations.length})`],
            ] as [TabKey, string][]
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              className={`tab-btn ${activeTab === key ? "active" : ""}`}
              onClick={() => setActiveTab(key)}
            >
              {label}
            </button>
          ))}
        </div>

        {activeTab === "profile" && profile && (
          <ProfileEditor
            profile={profile}
            token={token}
            onSaved={() => flashSuccess("Profilo aggiornato e sincronizzato via SSE!")}
            onError={setErrorMsg}
          />
        )}

        {activeTab === "experiences" && (
          <ExperiencesEditor
            items={experiences}
            token={token}
            onSaved={flashSuccess}
            onError={setErrorMsg}
          />
        )}

        {activeTab === "projects" && (
          <ProjectsEditor
            items={projects}
            token={token}
            onSaved={flashSuccess}
            onError={setErrorMsg}
          />
        )}

        {activeTab === "skills" && (
          <SkillsEditor
            items={skillGroups}
            token={token}
            onSaved={flashSuccess}
            onError={setErrorMsg}
          />
        )}

        {activeTab === "educations" && (
          <EducationsEditor
            items={educations}
            token={token}
            onSaved={flashSuccess}
            onError={setErrorMsg}
          />
        )}
      </main>
    </div>
  );
}

function ProfileEditor({
  profile,
  token,
  onSaved,
  onError,
}: {
  profile: Profile;
  token: string;
  onSaved: () => void;
  onError: (msg: string) => void;
}) {
  const [form, setForm] = useState<Profile>(profile);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setForm(profile);
  }, [profile]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await apiRequest(
        "/api/portfolio/profile",
        { method: "PUT", body: JSON.stringify(form) },
        token
      );
      onSaved();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Errore salvataggio profilo");
    } finally {
      setSaving(false);
    }
  };

  return (
    <form className="card admin-form" onSubmit={handleSubmit}>
      <h2>Profilo Principale &amp; Contatti</h2>
      <div className="form-grid-2">
        <label className="field-label">
          Nome completo
          <input
            className="input"
            value={form.full_name}
            onChange={(e) => setForm({ ...form, full_name: e.target.value })}
            required
          />
        </label>
        <label className="field-label">
          Ruolo / Headline
          <input
            className="input"
            value={form.headline}
            onChange={(e) => setForm({ ...form, headline: e.target.value })}
            required
          />
        </label>
        <label className="field-label">
          Iniziali Avatar
          <input
            className="input"
            maxLength={4}
            value={form.avatar_initials}
            onChange={(e) => setForm({ ...form, avatar_initials: e.target.value })}
          />
        </label>
        <label className="field-label">
          Anni di esperienza
          <input
            className="input"
            value={form.years_experience}
            onChange={(e) => setForm({ ...form, years_experience: e.target.value })}
          />
        </label>
        <label className="field-label">
          Località
          <input
            className="input"
            value={form.location}
            onChange={(e) => setForm({ ...form, location: e.target.value })}
          />
        </label>
        <label className="field-label">
          Email
          <input
            className="input"
            value={form.email}
            onChange={(e) => setForm({ ...form, email: e.target.value })}
          />
        </label>
        <label className="field-label">
          GitHub URL
          <input
            className="input"
            value={form.github_url}
            onChange={(e) => setForm({ ...form, github_url: e.target.value })}
          />
        </label>
        <label className="field-label">
          LinkedIn URL
          <input
            className="input"
            value={form.linkedin_url}
            onChange={(e) => setForm({ ...form, linkedin_url: e.target.value })}
          />
        </label>
        <label className="field-label">
          Sito Web
          <input
            className="input"
            value={form.website_url}
            onChange={(e) => setForm({ ...form, website_url: e.target.value })}
          />
        </label>
        <label className="checkbox-label">
          <input
            type="checkbox"
            checked={form.available_for_hire}
            onChange={(e) =>
              setForm({ ...form, available_for_hire: e.target.checked })
            }
          />
          Disponibile per nuove opportunità
        </label>
      </div>

      <label className="field-label">
        Tagline breve
        <input
          className="input"
          value={form.tagline}
          onChange={(e) => setForm({ ...form, tagline: e.target.value })}
        />
      </label>

      <label className="field-label">
        Bio / Presentazione
        <textarea
          className="textarea"
          rows={4}
          value={form.bio}
          onChange={(e) => setForm({ ...form, bio: e.target.value })}
        />
      </label>

      <div className="form-actions">
        <button type="submit" className="btn-primary" disabled={saving}>
          {saving ? "Salvataggio..." : "Salva Profilo (Live Patch)"}
        </button>
      </div>
    </form>
  );
}

const EMPTY_EXP = {
  role: "",
  company: "",
  location: "",
  period: "",
  is_current: false,
  summary: "",
  highlightsText: "",
  techText: "",
  sort_order: 1,
};

function ExperiencesEditor({
  items,
  token,
  onSaved,
  onError,
}: {
  items: Experience[];
  token: string;
  onSaved: (msg: string) => void;
  onError: (msg: string) => void;
}) {
  const [editingId, setEditingId] = useState<number | null>(null);
  const [form, setForm] = useState(EMPTY_EXP);
  const [saving, setSaving] = useState(false);

  const startEdit = (exp: Experience) => {
    setEditingId(exp.id);
    setForm({
      role: exp.role,
      company: exp.company,
      location: exp.location,
      period: exp.period,
      is_current: exp.is_current,
      summary: exp.summary,
      highlightsText: exp.highlights.join("\n"),
      techText: exp.technologies.join(", "),
      sort_order: exp.sort_order,
    });
  };

  const resetForm = () => {
    setEditingId(null);
    setForm(EMPTY_EXP);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    const payload = {
      role: form.role,
      company: form.company,
      location: form.location,
      period: form.period,
      is_current: form.is_current,
      summary: form.summary,
      highlights: form.highlightsText
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean),
      technologies: form.techText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
      sort_order: Number(form.sort_order) || 0,
    };

    try {
      if (editingId) {
        await apiRequest(
          `/api/portfolio/experiences/${editingId}`,
          { method: "PUT", body: JSON.stringify(payload) },
          token
        );
        onSaved("Esperienza aggiornata in tempo reale!");
      } else {
        await apiRequest(
          "/api/portfolio/experiences",
          { method: "POST", body: JSON.stringify(payload) },
          token
        );
        onSaved("Nuova esperienza aggiunta!");
      }
      resetForm();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Errore salvataggio");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (id: number) => {
    try {
      await apiRequest(`/api/portfolio/experiences/${id}`, { method: "DELETE" }, token);
      if (editingId === id) resetForm();
      onSaved("Esperienza rimossa!");
    } catch (err) {
      onError(err instanceof Error ? err.message : "Errore eliminazione");
    }
  };

  return (
    <div className="admin-split">
      <form className="card admin-form" onSubmit={handleSubmit}>
        <h2>{editingId ? `Modifica Esperienza #${editingId}` : "Aggiungi Esperienza"}</h2>
        <div className="form-grid-2">
          <label className="field-label">
            Ruolo
            <input
              className="input"
              value={form.role}
              onChange={(e) => setForm({ ...form, role: e.target.value })}
              required
            />
          </label>
          <label className="field-label">
            Azienda
            <input
              className="input"
              value={form.company}
              onChange={(e) => setForm({ ...form, company: e.target.value })}
              required
            />
          </label>
          <label className="field-label">
            Periodo (es. 2023 — Present)
            <input
              className="input"
              value={form.period}
              onChange={(e) => setForm({ ...form, period: e.target.value })}
              required
            />
          </label>
          <label className="field-label">
            Località
            <input
              className="input"
              value={form.location}
              onChange={(e) => setForm({ ...form, location: e.target.value })}
            />
          </label>
          <label className="field-label">
            Ordine visualizzazione
            <input
              type="number"
              className="input"
              value={form.sort_order}
              onChange={(e) =>
                setForm({ ...form, sort_order: Number(e.target.value) })
              }
            />
          </label>
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={form.is_current}
              onChange={(e) => setForm({ ...form, is_current: e.target.checked })}
            />
            Posizione attuale (CURRENT)
          </label>
        </div>

        <label className="field-label">
          Descrizione breve
          <textarea
            className="textarea"
            rows={2}
            value={form.summary}
            onChange={(e) => setForm({ ...form, summary: e.target.value })}
          />
        </label>

        <label className="field-label">
          Risultati chiave (uno per riga)
          <textarea
            className="textarea"
            rows={4}
            placeholder={"Ridotto il tempo di deploy del 60%\nAutomatizzato cluster K3s con Flux CD"}
            value={form.highlightsText}
            onChange={(e) => setForm({ ...form, highlightsText: e.target.value })}
          />
        </label>

        <label className="field-label">
          Tecnologie (separate da virgola)
          <input
            className="input"
            placeholder="Kubernetes, Terraform, Python, FastAPI"
            value={form.techText}
            onChange={(e) => setForm({ ...form, techText: e.target.value })}
          />
        </label>

        <div className="form-actions">
          <button type="submit" className="btn-primary" disabled={saving}>
            {saving
              ? "Salvataggio..."
              : editingId
              ? "Aggiorna Esperienza"
              : "Aggiungi Esperienza"}
          </button>
          {editingId && (
            <button type="button" className="btn-secondary" onClick={resetForm}>
              Annulla modifica
            </button>
          )}
        </div>
      </form>

      <div className="stack-list">
        {items.map((item) => (
          <div key={item.id} className="card admin-item-card">
            <div>
              <strong>{item.role}</strong> — {item.company}
              <div className="muted-sm">{item.period}</div>
            </div>
            <div className="item-actions">
              <button
                type="button"
                className="btn-secondary"
                onClick={() => startEdit(item)}
              >
                Modifica
              </button>
              <button
                type="button"
                className="btn-danger"
                onClick={() => handleDelete(item.id)}
              >
                Elimina
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

const EMPTY_PROJ = {
  title: "",
  subtitle: "",
  description: "",
  architecture_notes: "",
  repo_url: "",
  live_url: "",
  techText: "",
  featured: true,
  sort_order: 1,
};

function ProjectsEditor({
  items,
  token,
  onSaved,
  onError,
}: {
  items: Project[];
  token: string;
  onSaved: (msg: string) => void;
  onError: (msg: string) => void;
}) {
  const [editingId, setEditingId] = useState<number | null>(null);
  const [form, setForm] = useState(EMPTY_PROJ);
  const [saving, setSaving] = useState(false);

  const startEdit = (p: Project) => {
    setEditingId(p.id);
    setForm({
      title: p.title,
      subtitle: p.subtitle,
      description: p.description,
      architecture_notes: p.architecture_notes,
      repo_url: p.repo_url,
      live_url: p.live_url,
      techText: p.technologies.join(", "),
      featured: p.featured,
      sort_order: p.sort_order,
    });
  };

  const resetForm = () => {
    setEditingId(null);
    setForm(EMPTY_PROJ);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    const payload = {
      title: form.title,
      subtitle: form.subtitle,
      description: form.description,
      architecture_notes: form.architecture_notes,
      repo_url: form.repo_url,
      live_url: form.live_url,
      technologies: form.techText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
      featured: form.featured,
      sort_order: Number(form.sort_order) || 0,
    };

    try {
      if (editingId) {
        await apiRequest(
          `/api/portfolio/projects/${editingId}`,
          { method: "PUT", body: JSON.stringify(payload) },
          token
        );
        onSaved("Progetto aggiornato!");
      } else {
        await apiRequest(
          "/api/portfolio/projects",
          { method: "POST", body: JSON.stringify(payload) },
          token
        );
        onSaved("Nuovo progetto aggiunto!");
      }
      resetForm();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Errore salvataggio progetto");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (id: number) => {
    try {
      await apiRequest(`/api/portfolio/projects/${id}`, { method: "DELETE" }, token);
      if (editingId === id) resetForm();
      onSaved("Progetto rimosso!");
    } catch (err) {
      onError(err instanceof Error ? err.message : "Errore eliminazione");
    }
  };

  return (
    <div className="admin-split">
      <form className="card admin-form" onSubmit={handleSubmit}>
        <h2>{editingId ? `Modifica Progetto #${editingId}` : "Aggiungi Progetto"}</h2>
        <div className="form-grid-2">
          <label className="field-label">
            Titolo progetto
            <input
              className="input"
              value={form.title}
              onChange={(e) => setForm({ ...form, title: e.target.value })}
              required
            />
          </label>
          <label className="field-label">
            Sottotitolo
            <input
              className="input"
              value={form.subtitle}
              onChange={(e) => setForm({ ...form, subtitle: e.target.value })}
            />
          </label>
          <label className="field-label">
            Repository URL
            <input
              className="input"
              value={form.repo_url}
              onChange={(e) => setForm({ ...form, repo_url: e.target.value })}
            />
          </label>
          <label className="field-label">
            Live URL
            <input
              className="input"
              value={form.live_url}
              onChange={(e) => setForm({ ...form, live_url: e.target.value })}
            />
          </label>
          <label className="field-label">
            Ordine
            <input
              type="number"
              className="input"
              value={form.sort_order}
              onChange={(e) =>
                setForm({ ...form, sort_order: Number(e.target.value) })
              }
            />
          </label>
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={form.featured}
              onChange={(e) => setForm({ ...form, featured: e.target.checked })}
            />
            In evidenza (FEATURED)
          </label>
        </div>

        <label className="field-label">
          Descrizione
          <textarea
            className="textarea"
            rows={3}
            value={form.description}
            onChange={(e) => setForm({ ...form, description: e.target.value })}
          />
        </label>

        <label className="field-label">
          Note architetturali
          <input
            className="input"
            value={form.architecture_notes}
            onChange={(e) =>
              setForm({ ...form, architecture_notes: e.target.value })
            }
          />
        </label>

        <label className="field-label">
          Tecnologie (separate da virgola)
          <input
            className="input"
            value={form.techText}
            onChange={(e) => setForm({ ...form, techText: e.target.value })}
          />
        </label>

        <div className="form-actions">
          <button type="submit" className="btn-primary" disabled={saving}>
            {saving
              ? "Salvataggio..."
              : editingId
              ? "Aggiorna Progetto"
              : "Aggiungi Progetto"}
          </button>
          {editingId && (
            <button type="button" className="btn-secondary" onClick={resetForm}>
              Annulla
            </button>
          )}
        </div>
      </form>

      <div className="stack-list">
        {items.map((item) => (
          <div key={item.id} className="card admin-item-card">
            <div>
              <strong>{item.title}</strong>
              <div className="muted-sm">{item.subtitle}</div>
            </div>
            <div className="item-actions">
              <button
                type="button"
                className="btn-secondary"
                onClick={() => startEdit(item)}
              >
                Modifica
              </button>
              <button
                type="button"
                className="btn-danger"
                onClick={() => handleDelete(item.id)}
              >
                Elimina
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function SkillsEditor({
  items,
  token,
  onSaved,
  onError,
}: {
  items: SkillGroup[];
  token: string;
  onSaved: (msg: string) => void;
  onError: (msg: string) => void;
}) {
  const [editingId, setEditingId] = useState<number | null>(null);
  const [category, setCategory] = useState("");
  const [sortOrder, setSortOrder] = useState(1);
  const [skills, setSkills] = useState<SkillItem[]>([{ name: "", level: 90 }]);
  const [saving, setSaving] = useState(false);

  const startEdit = (sg: SkillGroup) => {
    setEditingId(sg.id);
    setCategory(sg.category);
    setSortOrder(sg.sort_order);
    setSkills(sg.skills.length ? sg.skills : [{ name: "", level: 90 }]);
  };

  const resetForm = () => {
    setEditingId(null);
    setCategory("");
    setSortOrder(1);
    setSkills([{ name: "", level: 90 }]);
  };

  const updateSkillRow = (idx: number, patch: Partial<SkillItem>) => {
    setSkills((prev) =>
      prev.map((row, i) => (i === idx ? { ...row, ...patch } : row))
    );
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    const cleaned = skills
      .map((s) => ({ name: s.name.trim(), level: Number(s.level) || 85 }))
      .filter((s) => s.name.length > 0);

    const payload = {
      category,
      icon: "layers",
      skills: cleaned,
      sort_order: Number(sortOrder) || 0,
    };

    try {
      if (editingId) {
        await apiRequest(
          `/api/portfolio/skill-groups/${editingId}`,
          { method: "PUT", body: JSON.stringify(payload) },
          token
        );
        onSaved("Categoria competenze aggiornata!");
      } else {
        await apiRequest(
          "/api/portfolio/skill-groups",
          { method: "POST", body: JSON.stringify(payload) },
          token
        );
        onSaved("Nuova categoria competenze creata!");
      }
      resetForm();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Errore salvataggio competenze");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (id: number) => {
    try {
      await apiRequest(`/api/portfolio/skill-groups/${id}`, { method: "DELETE" }, token);
      if (editingId === id) resetForm();
      onSaved("Categoria eliminata!");
    } catch (err) {
      onError(err instanceof Error ? err.message : "Errore eliminazione");
    }
  };

  return (
    <div className="admin-split">
      <form className="card admin-form" onSubmit={handleSubmit}>
        <h2>
          {editingId ? `Modifica Categoria #${editingId}` : "Nuova Categoria Competenze"}
        </h2>
        <div className="form-grid-2">
          <label className="field-label">
            Nome Categoria
            <input
              className="input"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              required
            />
          </label>
          <label className="field-label">
            Ordine
            <input
              type="number"
              className="input"
              value={sortOrder}
              onChange={(e) => setSortOrder(Number(e.target.value))}
            />
          </label>
        </div>

        <div className="skill-editor-rows">
          {skills.map((sk, idx) => (
            <div key={idx} className="skill-edit-row">
              <input
                className="input"
                placeholder="Nome competenza (es. Kubernetes)"
                value={sk.name}
                onChange={(e) => updateSkillRow(idx, { name: e.target.value })}
              />
              <input
                type="range"
                min={10}
                max={100}
                value={sk.level}
                onChange={(e) =>
                  updateSkillRow(idx, { level: Number(e.target.value) })
                }
              />
              <span className="skill-pct">{sk.level}%</span>
              <button
                type="button"
                className="btn-danger"
                onClick={() =>
                  setSkills((prev) => prev.filter((_, i) => i !== idx))
                }
              >
                ✕
              </button>
            </div>
          ))}
        </div>

        <div>
          <button
            type="button"
            className="btn-secondary"
            onClick={() => setSkills((prev) => [...prev, { name: "", level: 90 }])}
          >
            + Aggiungi competenza
          </button>
        </div>

        <div className="form-actions">
          <button type="submit" className="btn-primary" disabled={saving}>
            {saving
              ? "Salvataggio..."
              : editingId
              ? "Aggiorna Categoria"
              : "Crea Categoria"}
          </button>
          {editingId && (
            <button type="button" className="btn-secondary" onClick={resetForm}>
              Annulla
            </button>
          )}
        </div>
      </form>

      <div className="stack-list">
        {items.map((item) => (
          <div key={item.id} className="card admin-item-card">
            <div>
              <strong>{item.category}</strong>
              <div className="muted-sm">
                {item.skills.map((s) => `${s.name} (${s.level}%)`).join(" · ")}
              </div>
            </div>
            <div className="item-actions">
              <button
                type="button"
                className="btn-secondary"
                onClick={() => startEdit(item)}
              >
                Modifica
              </button>
              <button
                type="button"
                className="btn-danger"
                onClick={() => handleDelete(item.id)}
              >
                Elimina
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

const EMPTY_EDU = {
  degree: "",
  institution: "",
  period: "",
  badge: "",
  details: "",
  sort_order: 1,
};

function EducationsEditor({
  items,
  token,
  onSaved,
  onError,
}: {
  items: Education[];
  token: string;
  onSaved: (msg: string) => void;
  onError: (msg: string) => void;
}) {
  const [editingId, setEditingId] = useState<number | null>(null);
  const [form, setForm] = useState(EMPTY_EDU);
  const [saving, setSaving] = useState(false);

  const startEdit = (edu: Education) => {
    setEditingId(edu.id);
    setForm({
      degree: edu.degree,
      institution: edu.institution,
      period: edu.period,
      badge: edu.badge,
      details: edu.details,
      sort_order: edu.sort_order,
    });
  };

  const resetForm = () => {
    setEditingId(null);
    setForm(EMPTY_EDU);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      if (editingId) {
        await apiRequest(
          `/api/portfolio/educations/${editingId}`,
          { method: "PUT", body: JSON.stringify(form) },
          token
        );
        onSaved("Formazione aggiornata!");
      } else {
        await apiRequest(
          "/api/portfolio/educations",
          { method: "POST", body: JSON.stringify(form) },
          token
        );
        onSaved("Voce formazione aggiunta!");
      }
      resetForm();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Errore salvataggio formazione");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (id: number) => {
    try {
      await apiRequest(`/api/portfolio/educations/${id}`, { method: "DELETE" }, token);
      if (editingId === id) resetForm();
      onSaved("Voce formazione eliminata!");
    } catch (err) {
      onError(err instanceof Error ? err.message : "Errore eliminazione");
    }
  };

  return (
    <div className="admin-split">
      <form className="card admin-form" onSubmit={handleSubmit}>
        <h2>
          {editingId
            ? `Modifica Formazione #${editingId}`
            : "Aggiungi Formazione / Certificazione"}
        </h2>
        <div className="form-grid-2">
          <label className="field-label">
            Titolo / Certificazione
            <input
              className="input"
              value={form.degree}
              onChange={(e) => setForm({ ...form, degree: e.target.value })}
              required
            />
          </label>
          <label className="field-label">
            Istituto / Ente
            <input
              className="input"
              value={form.institution}
              onChange={(e) => setForm({ ...form, institution: e.target.value })}
              required
            />
          </label>
          <label className="field-label">
            Periodo / Anno
            <input
              className="input"
              value={form.period}
              onChange={(e) => setForm({ ...form, period: e.target.value })}
            />
          </label>
          <label className="field-label">
            Badge (es. CKA / Laurea)
            <input
              className="input"
              value={form.badge}
              onChange={(e) => setForm({ ...form, badge: e.target.value })}
            />
          </label>
        </div>

        <label className="field-label">
          Dettagli
          <textarea
            className="textarea"
            rows={3}
            value={form.details}
            onChange={(e) => setForm({ ...form, details: e.target.value })}
          />
        </label>

        <div className="form-actions">
          <button type="submit" className="btn-primary" disabled={saving}>
            {saving
              ? "Salvataggio..."
              : editingId
              ? "Aggiorna Formazione"
              : "Aggiungi Formazione"}
          </button>
          {editingId && (
            <button type="button" className="btn-secondary" onClick={resetForm}>
              Annulla
            </button>
          )}
        </div>
      </form>

      <div className="stack-list">
        {items.map((item) => (
          <div key={item.id} className="card admin-item-card">
            <div>
              <strong>{item.degree}</strong> — {item.institution}
              <div className="muted-sm">{item.period}</div>
            </div>
            <div className="item-actions">
              <button
                type="button"
                className="btn-secondary"
                onClick={() => startEdit(item)}
              >
                Modifica
              </button>
              <button
                type="button"
                className="btn-danger"
                onClick={() => handleDelete(item.id)}
              >
                Elimina
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
