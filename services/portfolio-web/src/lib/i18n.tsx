"use client";

import React, { createContext, useContext, useEffect, useState } from "react";
import type { LangCode } from "./locale";

export type { LangCode };

export const LANG_OPTIONS: { code: LangCode; label: string }[] = [
  { code: "en", label: "🇬🇧 English" },
  { code: "it", label: "🇮🇹 Italiano" },
  { code: "es", label: "🇪🇸 Español" },
  { code: "fr", label: "🇫🇷 Français" },
  { code: "de", label: "🇩🇪 Deutsch" },
  { code: "pl", label: "🇵🇱 Polski" },
  { code: "no", label: "🇳🇴 Norsk" },
];

type Dict = Record<string, string>;

const DICT: Record<LangCode, Dict> = {
  en: {
    nav_stack: "Stack", nav_projects: "Projects", nav_experience: "Experience", nav_education: "Education",
    nav_fx: "💱 Monetise ↗", nav_visitors: "🌍 Visitors Map ↗", nav_metrics: "📊 K3s Metrics ↗", nav_print: "Print / PDF",
    years_exp: "Years Exp.",
    avail_open: "Open to Cloud / DevOps / SRE Opportunities", avail_closed: "Currently Engaged",
    btn_github: "GitHub Profile ↗", btn_monetise: "💱 Monetise Lab ↗", btn_visitors: "🌍 Live Visitors Map ↗", btn_metrics: "📊 K3s Metrics ↗",
    eyebrow_skills: "CORE COMPETENCIES", title_skills: "Technical Stack & Engineering Matrix",
    eyebrow_projects: "OPEN SOURCE & ARCHITECTURE", title_projects: "Featured Infrastructure & Platform Projects",
    featured: "FEATURED", arch_label: "Architecture:", code_link: "Code ↗", live_link: "Live ↗",
    eyebrow_exp: "CAREER TRACK", title_exp: "Professional Experience", current: "CURRENT",
    eyebrow_edu: "CREDENTIALS & FOCUS", title_edu: "Education & Certifications",
    footer_title: "danisc4rp4 K3s Cloud-Native Portfolio",
    footer_desc: "Direct SSR via Kubernetes DNS · Zero-middleware L7 Traefik routing · PostgreSQL LISTEN/NOTIFY → FastAPI SSE → Redux granular entity frames.",
  },
  it: {
    nav_stack: "Competenze", nav_projects: "Progetti", nav_experience: "Esperienze", nav_education: "Formazione",
    nav_fx: "💱 Monetise ↗", nav_visitors: "🌍 Mappa Visite ↗", nav_metrics: "📊 Metriche K3s ↗", nav_print: "Stampa / PDF",
    years_exp: "Anni Esp.",
    avail_open: "Disponibile per opportunità Cloud / DevOps / SRE", avail_closed: "Attualmente Impegnata",
    btn_github: "Profilo GitHub ↗", btn_monetise: "💱 Monetise Lab ↗", btn_visitors: "🌍 Mappa Visitatori Live ↗", btn_metrics: "📊 Metriche K3s ↗",
    eyebrow_skills: "COMPETENZE PRINCIPALI", title_skills: "Stack Tecnico & Matrice Ingegneristica",
    eyebrow_projects: "OPEN SOURCE & ARCHITETTURA", title_projects: "Progetti di Infrastruttura & Piattaforma",
    featured: "IN EVIDENZA", arch_label: "Architettura:", code_link: "Codice ↗", live_link: "Live ↗",
    eyebrow_exp: "PERCORSO PROFESSIONALE", title_exp: "Esperienza Professionale", current: "ATTUALE",
    eyebrow_edu: "TITOLI & CERTIFICAZIONI", title_edu: "Formazione & Certificazioni",
    footer_title: "danisc4rp4 Portfolio Cloud-Native su K3s",
    footer_desc: "SSR diretto via Kubernetes DNS · Routing L7 Traefik · PostgreSQL LISTEN/NOTIFY → FastAPI SSE → aggiornamenti granulari Redux.",
  },
  es: {
    nav_stack: "Stack", nav_projects: "Proyectos", nav_experience: "Experiencia", nav_education: "Formación",
    nav_fx: "💱 Monetise ↗", nav_visitors: "🌍 Mapa Visitas ↗", nav_metrics: "📊 Métricas K3s ↗", nav_print: "Imprimir / PDF",
    years_exp: "Años Exp.",
    avail_open: "Abierta a oportunidades Cloud / DevOps / SRE", avail_closed: "Actualmente Ocupada",
    btn_github: "Perfil GitHub ↗", btn_monetise: "💱 Monetise Lab ↗", btn_visitors: "🌍 Mapa Visitantes Live ↗", btn_metrics: "📊 Métricas K3s ↗",
    eyebrow_skills: "COMPETENCIAS CLAVE", title_skills: "Stack Técnico y Matriz de Ingeniería",
    eyebrow_projects: "OPEN SOURCE Y ARQUITECTURA", title_projects: "Proyectos de Infraestructura y Plataforma",
    featured: "DESTACADO", arch_label: "Arquitectura:", code_link: "Código ↗", live_link: "En vivo ↗",
    eyebrow_exp: "TRAYECTORIA", title_exp: "Experiencia Profesional", current: "ACTUAL",
    eyebrow_edu: "CREDENCIALES", title_edu: "Formación y Certificaciones",
    footer_title: "danisc4rp4 Portfolio Cloud-Native en K3s",
    footer_desc: "SSR directo vía Kubernetes DNS · Enrutamiento L7 Traefik · PostgreSQL LISTEN/NOTIFY → FastAPI SSE → Redux en tiempo real.",
  },
  fr: {
    nav_stack: "Compétences", nav_projects: "Projets", nav_experience: "Expérience", nav_education: "Formation",
    nav_fx: "💱 Monetise ↗", nav_visitors: "🌍 Carte Visiteurs ↗", nav_metrics: "📊 Métriques K3s ↗", nav_print: "Imprimer / PDF",
    years_exp: "Ans d'Exp.",
    avail_open: "Ouverte aux opportunités Cloud / DevOps / SRE", avail_closed: "Actuellement en Poste",
    btn_github: "Profil GitHub ↗", btn_monetise: "💱 Monetise Lab ↗", btn_visitors: "🌍 Carte Visiteurs Live ↗", btn_metrics: "📊 Métriques K3s ↗",
    eyebrow_skills: "COMPÉTENCES CLÉS", title_skills: "Stack Technique & Matrice d'Ingénierie",
    eyebrow_projects: "OPEN SOURCE & ARCHITECTURE", title_projects: "Projets d'Infrastructure & Plateforme",
    featured: "EN VEDETTE", arch_label: "Architecture :", code_link: "Code ↗", live_link: "En ligne ↗",
    eyebrow_exp: "PARCOURS", title_exp: "Expérience Professionnelle", current: "ACTUEL",
    eyebrow_edu: "DIPLÔMES & CERTIFICATIONS", title_edu: "Formation & Certifications",
    footer_title: "danisc4rp4 Portfolio Cloud-Native sur K3s",
    footer_desc: "SSR direct via Kubernetes DNS · Routage L7 Traefik · PostgreSQL LISTEN/NOTIFY → FastAPI SSE → Redux en temps réel.",
  },
  de: {
    nav_stack: "Stack", nav_projects: "Projekte", nav_experience: "Erfahrung", nav_education: "Ausbildung",
    nav_fx: "💱 Monetise ↗", nav_visitors: "🌍 Besucherkarte ↗", nav_metrics: "📊 K3s Metriken ↗", nav_print: "Drucken / PDF",
    years_exp: "Jahre Erf.",
    avail_open: "Offen für Cloud / DevOps / SRE Positionen", avail_closed: "Aktuell Gebunden",
    btn_github: "GitHub Profil ↗", btn_monetise: "💱 Monetise Lab ↗", btn_visitors: "🌍 Live Besucherkarte ↗", btn_metrics: "📊 K3s Metriken ↗",
    eyebrow_skills: "KERNKOMPETENZEN", title_skills: "Technischer Stack & Engineering-Matrix",
    eyebrow_projects: "OPEN SOURCE & ARCHITEKTUR", title_projects: "Infrastruktur- & Plattformprojekte",
    featured: "HIGHLIGHT", arch_label: "Architektur:", code_link: "Code ↗", live_link: "Live ↗",
    eyebrow_exp: "WERDEGANG", title_exp: "Berufserfahrung", current: "AKTUELL",
    eyebrow_edu: "ZERTIFIZIERUNGEN", title_edu: "Ausbildung & Zertifikate",
    footer_title: "danisc4rp4 K3s Cloud-Native Portfolio",
    footer_desc: "Direktes SSR über Kubernetes DNS · L7 Traefik Routing · PostgreSQL LISTEN/NOTIFY → FastAPI SSE → Redux Live-Updates.",
  },
  pl: {
    nav_stack: "Technologie", nav_projects: "Projekty", nav_experience: "Doświadczenie", nav_education: "Edukacja",
    nav_fx: "💱 Monetise ↗", nav_visitors: "🌍 Mapa Wizyt ↗", nav_metrics: "📊 Metryki K3s ↗", nav_print: "Drukuj / PDF",
    years_exp: "Lat Dośw.",
    avail_open: "Otwarta na oferty Cloud / DevOps / SRE", avail_closed: "Obecnie Zaangażowana",
    btn_github: "Profil GitHub ↗", btn_monetise: "💱 Monetise Lab ↗", btn_visitors: "🌍 Mapa Odwiedzających ↗", btn_metrics: "📊 Metryki K3s ↗",
    eyebrow_skills: "KLUCZOWE KOMPETENCJE", title_skills: "Stack Technologiczny i Macierz Inżynierska",
    eyebrow_projects: "OPEN SOURCE I ARCHITEKTURA", title_projects: "Wyróżnione Projekty Infrastrukturalne",
    featured: "WYRÓŻNIONY", arch_label: "Architektura:", code_link: "Kod ↗", live_link: "Live ↗",
    eyebrow_exp: "ŚCIEŻKA KARIERY", title_exp: "Doświadczenie Zawodowe", current: "OBECNIE",
    eyebrow_edu: "CERTYFIKATY I STUDIA", title_edu: "Wykształcenie i Certyfikaty",
    footer_title: "danisc4rp4 Cloud-Native Portfolio na K3s",
    footer_desc: "Bezpośrednie SSR przez Kubernetes DNS · Routing L7 Traefik · PostgreSQL LISTEN/NOTIFY → FastAPI SSE → Redux.",
  },
  no: {
    nav_stack: "Teknologi", nav_projects: "Prosjekter", nav_experience: "Erfaring", nav_education: "Utdanning",
    nav_fx: "💱 Monetise ↗", nav_visitors: "🌍 Besøkskart ↗", nav_metrics: "📊 K3s Metrikker ↗", nav_print: "Skriv ut / PDF",
    years_exp: "Års Erf.",
    avail_open: "Åpen for Cloud / DevOps / SRE muligheter", avail_closed: "For tiden opptatt",
    btn_github: "GitHub Profil ↗", btn_monetise: "💱 Monetise Lab ↗", btn_visitors: "🌍 Live Besøkskart ↗", btn_metrics: "📊 K3s Metrikker ↗",
    eyebrow_skills: "KJERNEKOMPETANSE", title_skills: "Teknisk Stack & Ingeniørmatrise",
    eyebrow_projects: "ÅPEN KILDEKODE & ARKITEKTUR", title_projects: "Utvalgte Infrastruktur- & Plattformprosjekter",
    featured: "UTVALGT", arch_label: "Arkitektur:", code_link: "Kode ↗", live_link: "Live ↗",
    eyebrow_exp: "KARRIERE", title_exp: "Arbeidserfaring", current: "NÅVÆRENDE",
    eyebrow_edu: "UTDANNING & SERTIFISERINGER", title_edu: "Utdanning & Sertifiseringer",
    footer_title: "danisc4rp4 K3s Cloud-Native Portefølje",
    footer_desc: "Direkte SSR via Kubernetes DNS · L7 Traefik ruting · PostgreSQL LISTEN/NOTIFY → FastAPI SSE → Redux sanntidsoppdateringer.",
  },
};

interface I18nCtx {
  lang: LangCode;
  setLang: (l: LangCode) => void;
  t: (key: string) => string;
}

const LanguageContext = createContext<I18nCtx>({
  lang: "en",
  setLang: () => {},
  t: (k) => DICT.en[k] || k,
});

export function LanguageProvider({
  initialLang,
  children,
}: {
  initialLang: LangCode;
  children: React.ReactNode;
}) {
  const [lang, setLangState] = useState<LangCode>(initialLang);

  useEffect(() => {
    try {
      const saved = localStorage.getItem("danisc4rp4_lang") as LangCode | null;
      if (saved && DICT[saved]) {
        setLangState(saved);
      }
    } catch {}
  }, []);

  const setLang = (next: LangCode) => {
    setLangState(next);
    try {
      localStorage.setItem("danisc4rp4_lang", next);
      document.documentElement.lang = next;
    } catch {}
  };

  const t = (key: string) => (DICT[lang] && DICT[lang][key]) || DICT.en[key] || key;

  return (
    <LanguageContext.Provider value={{ lang, setLang, t }}>
      {children}
    </LanguageContext.Provider>
  );
}

export function useI18n() {
  return useContext(LanguageContext);
}
