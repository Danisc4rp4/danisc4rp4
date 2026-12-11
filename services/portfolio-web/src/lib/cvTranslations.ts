import type { LangCode } from "./locale";
import type {
  Education,
  Experience,
  Profile,
  Project,
  SkillGroup,
} from "@/types/cv";

interface ProfileTr {
  headline: string;
  tagline: string;
  bio: string;
  location: string;
}

interface ExpTr {
  role: string;
  company: string;
  location: string;
  period: string;
  summary: string;
  highlights: string[];
}

interface ProjTr {
  title: string;
  subtitle: string;
  description: string;
  architecture_notes: string;
}

interface EduTr {
  degree: string;
  institution: string;
  period: string;
  details: string;
}

interface LangCVBundle {
  profile: ProfileTr;
  experiences: Record<number, ExpTr>;
  projects: Record<number, ProjTr>;
  skillCategories: Record<number, string>;
  skillNames: Record<string, string>;
  educations: Record<number, EduTr>;
}

const CV_TRANSLATIONS: Partial<Record<LangCode, LangCVBundle>> = {
  it: {
    profile: {
      headline: "Cloud / DevOps Engineer",
      tagline: "Architettura Multi-Cloud (Azure & AWS) · Kubernetes (AKS/EKS) · Linux Internals · Automazione Infrastruttura Python & AI",
      bio: "Cloud/DevOps Engineer con solide basi in Software Engineering e Linux Systems Engineering, specializzata in architetture multi-cloud (Azure e AWS). Esperta in automazione Python avanzata — incluso lo sviluppo di strumenti di Intelligenza Artificiale Generativa per generare codice Terraform strutturato — orchestrazione Kubernetes (AKS/EKS), ottimizzazione pipeline CI/CD e networking enterprise. Comprovata esperienza nell'automazione di infrastrutture cloud e nell'affidabilità mission-critical per ambienti finanziari ed enterprise di primo livello.",
      location: "Europa (Remoto)",
    },
    experiences: {
      1: {
        role: "Cloud Engineering",
        company: "Piattaforme Cloud Enterprise & Finanziarie",
        location: "Europa (Remoto)",
        period: "Attuale · 4 anni",
        summary: "Progettazione di infrastrutture enterprise multi-cloud sicure su Microsoft Azure e AWS, Landing Zone modulari in Terraform, piattaforme di osservabilità GitOps e automazione Python/AI.",
        highlights: [
          "Architettura Cloud Enterprise: progettazione e implementazione di piattaforme cloud scalabili su Microsoft Azure e AWS Landing Zones, inclusi Transit Gateway cross-account, Virtual WAN, Azure Policy e Key Vault.",
          "Infrastructure as Code & Automazione AI: creazione di moduli Terraform riutilizzabili per provisioning multi-ambiente e sviluppo di strumenti Python + AI Generativa per sintetizzare codice Terraform strutturato da prompt.",
          "Osservabilità Kubernetes & GitOps: gestione di 3 cluster Kubernetes ad alta disponibilità dedicati al monitoraggio Prometheus/Grafana per centinaia di team, scalando FluxCD e dashboarding as code con Kustomize.",
          "Onboarding Cloud & Container Internals: automazione del provisioning di subscription e Managed Identity in Python; hardening e ottimizzazione di immagini container Docker, Amazon Linux 2 e Alpine.",
        ],
      },
      2: {
        role: "DevOps Engineering",
        company: "Cloud-Native & Site Reliability Engineering",
        location: "Europa (Remoto)",
        period: "3 anni",
        summary: "Gestione di cluster Kubernetes di produzione (AKS/GKE), diagnostica approfondita di kernel Linux e nodi CNI, pipeline CI/CD enterprise e mentorship cloud-native.",
        highlights: [
          "Ownership Piattaforma Kubernetes: gestione di cluster di produzione Azure Kubernetes Service (AKS) e GCP/GKE in ambienti Dev/Prod, ottimizzando risorse e networking interno.",
          "Troubleshooting Nodi & Kernel Linux: diagnostica avanzata su nodi Ubuntu e Linux con journalctl, top, cgroups, systemd e iptables per risolvere saturazione disco, errori CNI e colli di bottiglia.",
          "Specialista CI/CD: progettazione di pipeline Azure DevOps end-to-end per validazione infrastrutturale, build container e deploy zero-downtime.",
          "Affidabilità Dati & Mentorship: monitoraggio e tuning delle prestazioni di Cassandra DB e formazione di ingegneri junior su sicurezza cloud-native e networking Kubernetes.",
        ],
      },
      3: {
        role: "Software Engineering",
        company: "Piattaforme Full-Stack, Backend & Sistemi Linux",
        location: "Europa (Remoto)",
        period: "8 anni",
        summary: "Sviluppo di microservizi backend distribuiti, piattaforme web full-stack, integrazioni ERP, automazione AWS AMI e sistemi Linux on-premise hardened nei settori fintech, travel, energia pulita ed enterprise.",
        highlights: [
          "Backend & Microservizi: sviluppo di microservizi .NET Core / .NET Framework con RabbitMQ e SQL Server, Django REST API, applicazioni enterprise Java/Spring e moduli custom Dynamics 365 & Odoo ERP.",
          "Full-Stack & Frontend: realizzazione di applicazioni web responsive con React, Redux, Angular, JavaScript e jQuery integrate con servizi REST scalabili.",
          "Infrastruttura & Sistemi Linux: automazione del provisioning AWS AMI con Packer e Ansible; configurazione di server Linux on-premise hardened (PostgreSQL, Nginx) e driver hardware kernel Linux.",
          "Leadership Agile: coordinamento di flussi Agile su Azure DevOps Boards/Sprints e ruolo di Scrum Master alla guida di team di sviluppo.",
        ],
      },
    },
    projects: {
      1: {
        title: "Hardened Workstation Engineering (Arch Linux)",
        subtitle: "Ambiente Linux Custom per SRE/Container · NVMe 4K LBA · LUKS2 + Btrfs",
        description: "Workstation Arch Linux personalizzata ad alte prestazioni ottimizzata per flussi SRE e container, con allineamento nativo 4K LBA su NVMe, cifratura disco LUKS2 con subvolumi Btrfs, compressione Zstd, snapshot atomici e laboratorio locale Kubernetes Minikube con hook kernel per ibernazione.",
        architecture_notes: "Allineamento NVMe 4K LBA • LUKS2 + subvolumi Btrfs (Zstd + snapshot atomici) • Minikube + swapfile ibernazione",
      },
      2: {
        title: "danisc4rp4 — Piattaforma Edge Locale K3s Zero-Trust",
        subtitle: "Kubernetes Self-Hosted + Cloudflare Tunnel + Flux CD + SOPS + Osservabilità",
        description: "Cluster K3s locale su Apple Silicon di livello produzione, provisionato in modo dichiarativo con OpenTofu/Terraform, esposto via Cloudflare Zero Trust Tunnel senza aprire porte firewall in ingresso, riconciliato con Flux CD GitOps, segreti cifrati SOPS/age e osservabilità Prometheus + dashboard Grafana GeoIP.",
        architecture_notes: "K3s (k3d) • Flux CD GitOps • SOPS + age • Cloudflare Tunnel • Next.js SSR + FastAPI + PostgreSQL LISTEN/NOTIFY • Prometheus & Grafana",
      },
      3: {
        title: "Monetise — Assistente Multi-Asset & Auto-Pilot Live",
        subtitle: "Wise FX Live, Trading 212 Live (Azioni EU/USA, Materie Prime, ETF) & Kraken Pro Maker 24/7",
        description: "Microservizio cloud-native Python FastAPI + PostgreSQL su K3s integrato con Wise API, Trading 212 Live API (esecuzione automatica multi-slot con Trailing Take-Profit) e Kraken Pro Spot (ordini LIMIT Maker 0.25% su 290+ cripto verificate) con modelli empirici a 90 giorni e streaming SSE in tempo reale.",
        architecture_notes: "FastAPI AsyncIO • PostgreSQL • SSE Streaming • Wise API • Trading 212 Live API • Kraken Pro API • Metriche Prometheus & Grafana",
      },
    },
    skillCategories: {
      1: "Cloud & Networking",
      2: "Containerizzazione & GitOps",
      3: "Infrastructure as Code & Automazione AI",
      4: "Sistemi Operativi & Linux Internals",
      5: "Ingegneria Dischi & Storage",
      6: "Lingue",
    },
    skillNames: {
      "Italian — Native": "Italiano — Madrelingua",
      "English — Proficient (C1–C2)": "Inglese — Fluente (C1–C2)",
      "Polish — A2": "Polacco — A2",
      "Norwegian — A1": "Norvegese — A1",
    },
    educations: {
      1: { degree: "Microsoft Certified: Azure Fundamentals (AZ-900)", institution: "Microsoft", period: "Certificata", details: "Certificazione ufficiale Microsoft su concetti cloud Azure, architettura, sicurezza e governance." },
      2: { degree: "HashiCorp: Terraform Basics", institution: "HashiCorp", period: "Certificata", details: "Fondamenti di Infrastructure as Code, gestione dello stato e provisioning modulare con Terraform." },
      3: { degree: "Laurea Magistrale in Informatica (Esami)", institution: "Università Statale", period: "2 anni", details: "Percorso di studi magistrali in Informatica (non conseguita)." },
      4: { degree: "Cisco Networking Academy CCNA2", institution: "Cisco Networking Academy", period: "Certificata", details: "Routing and Switching Essentials — protocolli di routing enterprise, VLAN e diagnostica di rete." },
      5: { degree: "Cisco Networking Academy CCNA1", institution: "Cisco Networking Academy", period: "Certificata", details: "Introduction to Networks — stack OSI/TCP-IP, subnetting e switching Ethernet." },
      6: { degree: "Abilitazione Ingegnere dell'Informazione", institution: "Esame di Stato", period: "Abilitata", details: "Abilitazione all'esercizio della professione di Ingegnere dell'Informazione — Voto: 110/120." },
      7: { degree: "Laurea Triennale in Informatica", institution: "Università Statale", period: "4 anni", details: "Laurea in Informatica — Voto finale: 106/110." },
    },
  },
  es: {
    profile: {
      headline: "Ingeniera Cloud / DevOps",
      tagline: "Arquitectura Multi-Cloud (Azure & AWS) · Kubernetes (AKS/EKS) · Linux Internals · Automatización Python & IA",
      bio: "Ingeniera Cloud/DevOps con sólida base en Ingeniería de Software y Sistemas Linux, especializada en arquitectura multi-cloud (Azure y AWS). Experta en automatización avanzada con Python — incluyendo herramientas de IA Generativa para sintetizar código Terraform estructurado — orquestación Kubernetes (AKS/EKS), optimización de pipelines CI/CD y redes empresariales.",
      location: "Europa (Remoto)",
    },
    experiences: {
      1: {
        role: "Cloud Engineering",
        company: "Plataformas Cloud Empresariales y Financieras",
        location: "Europa (Remoto)",
        period: "Actual · 4 años",
        summary: "Arquitectura de infraestructura multi-cloud segura en Microsoft Azure y AWS, Landing Zones modulares en Terraform, observabilidad GitOps y automatización con Python/IA.",
        highlights: [
          "Arquitectura Cloud Empresarial: diseño e implementación de plataformas escalables en Azure y AWS Landing Zones, Transit Gateway, Virtual WAN, Azure Policy y Key Vault.",
          "Infrastructure as Code & IA: plantillas modulares de Terraform y herramientas en Python + IA Generativa para generar código Terraform desde prompts.",
          "Observabilidad Kubernetes & GitOps: operación de 3 clústeres Kubernetes de alta disponibilidad con Prometheus/Grafana para cientos de equipos con FluxCD y Kustomize.",
          "Onboarding Cloud & Contenedores: automatización de suscripciones y Managed Identity en Python; hardening de imágenes Docker, Amazon Linux 2 y Alpine.",
        ],
      },
      2: {
        role: "DevOps Engineering",
        company: "Cloud-Native & Site Reliability Engineering",
        location: "Europa (Remoto)",
        period: "3 años",
        summary: "Gestión de clústeres Kubernetes en producción (AKS/GKE), diagnóstico profundo del kernel Linux y nodos CNI, pipelines CI/CD empresariales y mentoría.",
        highlights: [
          "Propiedad de Plataforma Kubernetes: administración de clústeres AKS y GKE en entornos Dev/Prod optimizando recursos y redes internas.",
          "Diagnóstico Linux & Kernel: resolución de incidencias en nodos Ubuntu/Linux con journalctl, top, cgroups, systemd e iptables.",
          "Especialista CI/CD: pipelines Azure DevOps end-to-end para validación de infraestructura, builds de contenedores y despliegues sin tiempo de inactividad.",
          "Fiabilidad de Datos & Mentoría: optimización de Cassandra DB y mentoría a ingenieros junior en seguridad cloud-native.",
        ],
      },
      3: {
        role: "Software Engineering",
        company: "Plataformas Full-Stack, Backend y Sistemas Linux",
        location: "Europa (Remoto)",
        period: "8 años",
        summary: "Desarrollo de microservicios backend distribuidos, plataformas web full-stack, integraciones ERP, automatización AWS AMI y servidores Linux on-premise.",
        highlights: [
          "Backend & Microservicios: microservicios .NET Core con RabbitMQ y SQL Server, Django REST APIs, apps Java/Spring y módulos Dynamics 365 & Odoo.",
          "Full-Stack & Frontend: aplicaciones web responsive con React, Redux, Angular y JavaScript conectadas a servicios REST.",
          "Infraestructura & Linux: automatización de AMIs en AWS con Packer y Ansible; servidores Linux hardened (PostgreSQL, Nginx) y drivers kernel.",
          "Liderazgo Agile: coordinación Agile en Azure DevOps Boards/Sprints y rol de Scrum Master.",
        ],
      },
    },
    projects: {
      1: {
        title: "Hardened Workstation Engineering (Arch Linux)",
        subtitle: "Entorno Linux SRE/Contenedores · NVMe 4K LBA · LUKS2 + Btrfs",
        description: "Estación de trabajo Arch Linux de alto rendimiento optimizada para SRE y contenedores, con alineación NVMe 4K LBA, cifrado LUKS2, subvolúmenes Btrfs con compresión Zstd, snapshots atómicos y laboratorio local Minikube.",
        architecture_notes: "NVMe 4K LBA • LUKS2 + Btrfs (Zstd + snapshots atómicos) • Minikube + hibernación",
      },
      2: {
        title: "danisc4rp4 — Plataforma Edge Local K3s Zero-Trust",
        subtitle: "Kubernetes Self-Hosted + Cloudflare Tunnel + Flux CD + SOPS + Observabilidad",
        description: "Clúster K3s local en Apple Silicon aprovisionado con OpenTofu/Terraform, expuesto mediante Cloudflare Zero Trust Tunnel sin abrir puertos, gestionado con Flux CD GitOps, cifrado SOPS/age y dashboards Prometheus + Grafana GeoIP.",
        architecture_notes: "K3s (k3d) • Flux CD GitOps • SOPS + age • Cloudflare Tunnel • Next.js SSR + FastAPI + PostgreSQL • Prometheus & Grafana",
      },
      3: {
        title: "Monetise — Asistente Multi-Activo y Auto-Pilot Live",
        subtitle: "Wise FX Live, Trading 212 Live (Acciones EU/USA, Materias Primas, ETF) & Kraken Pro 24/7",
        description: "Microservicio Python FastAPI + PostgreSQL en K3s integrado con Wise API, Trading 212 Live API (multi-slot automático con Trailing Take-Profit) y Kraken Pro Spot (órdenes LIMIT Maker 0.25% en 290+ criptos) con streaming SSE.",
        architecture_notes: "FastAPI AsyncIO • PostgreSQL • SSE • Wise API • Trading 212 Live API • Kraken Pro API • Prometheus",
      },
    },
    skillCategories: {
      1: "Cloud y Redes",
      2: "Contenedores y GitOps",
      3: "Infrastructure as Code y Automatización IA",
      4: "Sistemas Operativos y Linux Internals",
      5: "Ingeniería de Almacenamiento",
      6: "Idiomas",
    },
    skillNames: {
      "Italian — Native": "Italiano — Nativo",
      "English — Proficient (C1–C2)": "Inglés — Avanzado (C1–C2)",
      "Polish — A2": "Polaco — A2",
      "Norwegian — A1": "Noruego — A1",
    },
    educations: {
      1: { degree: "Microsoft Certified: Azure Fundamentals (AZ-900)", institution: "Microsoft", period: "Certificada", details: "Certificación oficial de conceptos cloud, arquitectura, seguridad y gobernanza en Azure." },
      2: { degree: "HashiCorp: Terraform Basics", institution: "HashiCorp", period: "Certificada", details: "Fundamentos de Infrastructure as Code y aprovisionamiento modular con Terraform." },
      3: { degree: "Máster en Informática (Cursos)", institution: "Universidad Pública", period: "2 años", details: "Estudios de posgrado en Informática (sin título final)." },
      4: { degree: "Cisco Networking Academy CCNA2", institution: "Cisco Networking Academy", period: "Certificada", details: "Routing and Switching Essentials — protocolos de enrutamiento, VLANs y diagnóstico." },
      5: { degree: "Cisco Networking Academy CCNA1", institution: "Cisco Networking Academy", period: "Certificada", details: "Introduction to Networks — pila OSI/TCP-IP, subnetting y switching Ethernet." },
      6: { degree: "Habilitación de Ingeniera de la Información", institution: "Examen Estatal", period: "Habilitada", details: "Habilitación profesional en Ingeniería de la Información — Nota: 110/120." },
      7: { degree: "Grado en Ingeniería Informática", institution: "Universidad Pública", period: "4 años", details: "Grado universitario en Informática — Nota final: 106/110." },
    },
  },
  fr: {
    profile: {
      headline: "Ingénieure Cloud / DevOps",
      tagline: "Architecture Multi-Cloud (Azure & AWS) · Kubernetes (AKS/EKS) · Linux Internals · Automatisation Python & IA",
      bio: "Ingénieure Cloud/DevOps alliant une solide expertise en Génie Logiciel et Systèmes Linux à l'architecture multi-cloud (Azure et AWS). Spécialiste en automatisation Python avancée — incluant des outils d'IA Générative produisant du code Terraform structuré — orchestration Kubernetes (AKS/EKS), pipelines CI/CD et réseaux d'entreprise.",
      location: "Europe (Télétravail)",
    },
    experiences: {
      1: {
        role: "Cloud Engineering",
        company: "Plateformes Cloud Entreprise & Financières",
        location: "Europe (Télétravail)",
        period: "Actuel · 4 ans",
        summary: "Conception d'infrastructures multi-cloud sécurisées sur Microsoft Azure et AWS, Landing Zones Terraform modulaires, observabilité GitOps et automatisation Python/IA.",
        highlights: [
          "Architecture Cloud Entreprise : plateformes évolutives sur Azure et AWS Landing Zones, Transit Gateway, Virtual WAN, Azure Policy et Key Vault.",
          "Infrastructure as Code & IA : modules Terraform réutilisables et outils Python + IA Générative générant du code Terraform à partir de prompts.",
          "Observabilité Kubernetes & GitOps : exploitation de 3 clusters Kubernetes haute disponibilité Prometheus/Grafana pour des centaines d'équipes avec FluxCD et Kustomize.",
          "Onboarding Cloud & Conteneurs : automatisation des abonnements et Managed Identity en Python ; durcissement d'images Docker, Amazon Linux 2 et Alpine.",
        ],
      },
      2: {
        role: "DevOps Engineering",
        company: "Cloud-Native & Site Reliability Engineering",
        location: "Europe (Télétravail)",
        period: "3 ans",
        summary: "Exploitation de clusters Kubernetes en production (AKS/GKE), diagnostic avancé du noyau Linux et des nœuds CNI, pipelines CI/CD et mentorat cloud-native.",
        highlights: [
          "Plateforme Kubernetes : gestion de clusters AKS et GKE en Dev/Prod, optimisation des ressources et du réseau interne.",
          "Diagnostic Linux & Noyau : analyse approfondie sur nœuds Ubuntu/Linux via journalctl, top, cgroups, systemd et iptables.",
          "Experte CI/CD : pipelines Azure DevOps de bout en bout pour la validation d'infrastructure, le build de conteneurs et les déploiements sans interruption.",
          "Fiabilité des Données & Mentorat : tuning de Cassandra DB et accompagnement d'ingénieurs juniors en sécurité cloud-native.",
        ],
      },
      3: {
        role: "Software Engineering",
        company: "Plateformes Full-Stack, Backend & Systèmes Linux",
        location: "Europe (Télétravail)",
        period: "8 ans",
        summary: "Développement de microservices backend distribués, applications web full-stack, intégrations ERP, automatisation AWS AMI et serveurs Linux durcis.",
        highlights: [
          "Backend & Microservices : microservices .NET Core avec RabbitMQ et SQL Server, APIs Django REST, apps Java/Spring et modules Dynamics 365 & Odoo.",
          "Full-Stack & Frontend : applications web responsive avec React, Redux, Angular et JavaScript adossées à des APIs REST.",
          "Infrastructure & Linux : automatisation AWS AMI avec Packer et Ansible ; serveurs Linux durcis (PostgreSQL, Nginx) et pilotes noyau.",
          "Leadership Agile : coordination Agile via Azure DevOps Boards/Sprints et rôle de Scrum Master.",
        ],
      },
    },
    projects: {
      1: {
        title: "Hardened Workstation Engineering (Arch Linux)",
        subtitle: "Environnement Linux SRE/Conteneurs · NVMe 4K LBA · LUKS2 + Btrfs",
        description: "Poste de travail Arch Linux haute performance optimisé pour le SRE et les conteneurs, avec alignement NVMe 4K LBA, chiffrement LUKS2, sous-volumes Btrfs Zstd, snapshots atomiques et labo Minikube.",
        architecture_notes: "NVMe 4K LBA • LUKS2 + Btrfs (Zstd + snapshots atomiques) • Minikube + hibernation",
      },
      2: {
        title: "danisc4rp4 — Plateforme Edge Locale K3s Zero-Trust",
        subtitle: "Kubernetes Auto-Hébergé + Cloudflare Tunnel + Flux CD + SOPS + Observabilité",
        description: "Cluster K3s local sur Apple Silicon provisionné avec OpenTofu/Terraform, exposé via Cloudflare Zero Trust Tunnel sans port ouvert, réconcilié par Flux CD GitOps avec chiffrement SOPS/age et tableaux de bord Prometheus + Grafana GeoIP.",
        architecture_notes: "K3s (k3d) • Flux CD GitOps • SOPS + age • Cloudflare Tunnel • Next.js SSR + FastAPI + PostgreSQL • Prometheus & Grafana",
      },
      3: {
        title: "Monetise — Assistant Multi-Actifs & Auto-Pilot Live",
        subtitle: "Wise FX Live, Trading 212 Live (Actions EU/US, Matières Premières, ETF) & Kraken Pro 24/7",
        description: "Microservice Python FastAPI + PostgreSQL sur K3s connecté à Wise API, Trading 212 Live API (multi-slot automatique avec Trailing Take-Profit) et Kraken Pro Spot (ordres LIMIT Maker 0.25% sur 290+ cryptos) en temps réel via SSE.",
        architecture_notes: "FastAPI AsyncIO • PostgreSQL • SSE • Wise API • Trading 212 Live API • Kraken Pro API • Prometheus",
      },
    },
    skillCategories: {
      1: "Cloud & Réseaux",
      2: "Conteneurisation & GitOps",
      3: "Infrastructure as Code & Automatisation IA",
      4: "Systèmes d'Exploitation & Linux Internals",
      5: "Ingénierie Disque & Stockage",
      6: "Langues",
    },
    skillNames: {
      "Italian — Native": "Italien — Langue maternelle",
      "English — Proficient (C1–C2)": "Anglais — Courant (C1–C2)",
      "Polish — A2": "Polonais — A2",
      "Norwegian — A1": "Norvégien — A1",
    },
    educations: {
      1: { degree: "Microsoft Certified: Azure Fundamentals (AZ-900)", institution: "Microsoft", period: "Certifiée", details: "Certification officielle Microsoft sur l'architecture, la sécurité et la gouvernance Azure." },
      2: { degree: "HashiCorp: Terraform Basics", institution: "HashiCorp", period: "Certifiée", details: "Fondamentaux de l'Infrastructure as Code et du provisionnement modulaire Terraform." },
      3: { degree: "Master en Informatique (Cours)", institution: "Université Publique", period: "2 ans", details: "Études de Master en Informatique (non diplômée)." },
      4: { degree: "Cisco Networking Academy CCNA2", institution: "Cisco Networking Academy", period: "Certifiée", details: "Routing and Switching Essentials — routage d'entreprise, VLANs et diagnostic réseau." },
      5: { degree: "Cisco Networking Academy CCNA1", institution: "Cisco Networking Academy", period: "Certifiée", details: "Introduction to Networks — pile OSI/TCP-IP, subnetting et commutation Ethernet." },
      6: { degree: "Habilitation d'Ingénieure de l'Information", institution: "Examen d'État", period: "Habilitée", details: "Qualification professionnelle d'Ingénieure de l'Information — Note : 110/120." },
      7: { degree: "Licence en Informatique (BSc)", institution: "Université Publique", period: "4 ans", details: "Diplôme universitaire en Informatique — Note finale : 106/110." },
    },
  },
  de: {
    profile: {
      headline: "Cloud / DevOps Engineer",
      tagline: "Multi-Cloud-Architektur (Azure & AWS) · Kubernetes (AKS/EKS) · Linux Internals · Python- & KI-Automatisierung",
      bio: "Cloud/DevOps Engineer mit starkem Fundament in Software Engineering und Linux Systems Engineering, spezialisiert auf Multi-Cloud-Architekturen (Azure und AWS). Expertin für fortgeschrittene Python-Automatisierung — einschließlich Generative-AI-Tools zur Erstellung von strukturiertem Terraform-Code — Kubernetes-Orchestrierung (AKS/EKS), CI/CD-Pipelines und Enterprise-Netzwerke.",
      location: "Europa (Remote)",
    },
    experiences: {
      1: {
        role: "Cloud Engineering",
        company: "Enterprise- & Finanz-Cloud-Plattformen",
        location: "Europa (Remote)",
        period: "Aktuell · 4 Jahre",
        summary: "Architektur sicherer Multi-Cloud-Infrastrukturen auf Microsoft Azure und AWS, modulare Terraform Landing Zones, GitOps-Observability und Python/KI-Automatisierung.",
        highlights: [
          "Enterprise-Cloud-Architektur: skalierbare Cloud-Plattformen auf Azure und AWS Landing Zones, Transit Gateway, Virtual WAN, Azure Policy und Key Vault.",
          "Infrastructure as Code & KI: modulare Terraform-Templates sowie Python + Generative-AI-Tooling zur Synthese von Terraform-Code aus Prompts.",
          "Kubernetes-Observability & GitOps: Betrieb von 3 hochverfügbaren Kubernetes-Clustern für Prometheus/Grafana-Monitoring mit FluxCD und Kustomize.",
          "Cloud-Onboarding & Container: Python-Automatisierung für Subscriptions und Managed Identities; Hardening von Docker-, Amazon-Linux-2- und Alpine-Images.",
        ],
      },
      2: {
        role: "DevOps Engineering",
        company: "Cloud-Native & Site Reliability Engineering",
        location: "Europa (Remote)",
        period: "3 Jahre",
        summary: "Verantwortung für produktive Kubernetes-Cluster (AKS/GKE), tiefe Linux-Kernel- und CNI-Node-Diagnose, Enterprise-CI/CD-Pipelines und Cloud-Native-Mentoring.",
        highlights: [
          "Kubernetes-Plattform-Ownership: Betrieb von AKS- und GKE-Clustern in Dev/Prod-Umgebungen inklusive Ressourcen- und Netzwerkoptimierung.",
          "Linux-Node- & Kernel-Troubleshooting: tiefgehende Diagnose mit journalctl, top, cgroups, systemd und iptables.",
          "CI/CD-Expertin: End-to-End Azure DevOps Pipelines für Infrastrukturvalidierung, Container-Builds und Zero-Downtime-Deployments.",
          "Daten-Zuverlässigkeit & Mentoring: Tuning von Cassandra DB sowie Mentoring von Junior-Engineers in Cloud-Native-Sicherheit.",
        ],
      },
      3: {
        role: "Software Engineering",
        company: "Full-Stack-, Backend- & Linux-Systemplattformen",
        location: "Europa (Remote)",
        period: "8 Jahre",
        summary: "Entwicklung verteilter Backend-Microservices, Full-Stack-Webplattformen, ERP-Integrationen, AWS-AMI-Automatisierung und gehärteter On-Premise-Linux-Systeme.",
        highlights: [
          "Backend & Microservices: .NET Core Microservices mit RabbitMQ und SQL Server, Django REST APIs, Java/Spring-Anwendungen sowie Dynamics 365 & Odoo.",
          "Full-Stack & Frontend: responsive Webanwendungen mit React, Redux, Angular und JavaScript auf Basis skalierbarer REST-Services.",
          "Infrastruktur & Linux: AWS-AMI-Provisionierung mit Packer und Ansible; gehärtete Linux-Server (PostgreSQL, Nginx) und Kernel-Treiber.",
          "Agile Führung: Koordination agiler Workflows in Azure DevOps Boards/Sprints und Rolle als Scrum Master.",
        ],
      },
    },
    projects: {
      1: {
        title: "Hardened Workstation Engineering (Arch Linux)",
        subtitle: "Custom SRE/Container Linux-Umgebung · NVMe 4K LBA · LUKS2 + Btrfs",
        description: "Hochleistungs-Arch-Linux-Workstation für SRE- und Container-Workflows mit nativer 4K-LBA-NVMe-Ausrichtung, LUKS2-Verschlüsselung, Btrfs-Subvolumes mit Zstd-Kompression, atomaren Snapshots und lokalem Minikube-Labor.",
        architecture_notes: "NVMe 4K LBA • LUKS2 + Btrfs (Zstd + atomare Snapshots) • Minikube + Hibernation",
      },
      2: {
        title: "danisc4rp4 — Zero-Trust Lokale K3s Edge-Plattform",
        subtitle: "Self-Hosted Kubernetes + Cloudflare Tunnel + Flux CD + SOPS + Observability",
        description: "Produktionsreifer lokaler Apple-Silicon-K3s-Cluster, deklarativ bereitgestellt mit OpenTofu/Terraform, exponiert über Cloudflare Zero Trust Tunnel ohne offene Ports, verwaltet per Flux CD GitOps mit SOPS/age und Prometheus + Grafana GeoIP.",
        architecture_notes: "K3s (k3d) • Flux CD GitOps • SOPS + age • Cloudflare Tunnel • Next.js SSR + FastAPI + PostgreSQL • Prometheus & Grafana",
      },
      3: {
        title: "Monetise — Multi-Asset-Assistent & Live Auto-Pilot",
        subtitle: "Wise FX Live, Trading 212 Live (EU/US-Aktien, Rohstoffe, ETFs) & Kraken Pro 24/7",
        description: "Cloud-nativer Python FastAPI + PostgreSQL Microservice auf K3s mit Wise API, Trading 212 Live API (Multi-Slot Auto-Pilot mit Trailing Take-Profit) und Kraken Pro Spot (0.25% Maker-LIMIT-Orders auf 290+ Kryptos) per Echtzeit-SSE.",
        architecture_notes: "FastAPI AsyncIO • PostgreSQL • SSE • Wise API • Trading 212 Live API • Kraken Pro API • Prometheus",
      },
    },
    skillCategories: {
      1: "Cloud & Netzwerke",
      2: "Containerisierung & GitOps",
      3: "Infrastructure as Code & KI-Automatisierung",
      4: "Betriebssysteme & Linux Internals",
      5: "Disk- & Storage-Engineering",
      6: "Sprachen",
    },
    skillNames: {
      "Italian — Native": "Italienisch — Muttersprache",
      "English — Proficient (C1–C2)": "Englisch — Verhandlungssicher (C1–C2)",
      "Polish — A2": "Polnisch — A2",
      "Norwegian — A1": "Norwegisch — A1",
    },
    educations: {
      1: { degree: "Microsoft Certified: Azure Fundamentals (AZ-900)", institution: "Microsoft", period: "Zertifiziert", details: "Offizielle Microsoft-Zertifizierung für Azure-Cloud-Konzepte, Architektur, Sicherheit und Governance." },
      2: { degree: "HashiCorp: Terraform Basics", institution: "HashiCorp", period: "Zertifiziert", details: "Grundlagen von Infrastructure as Code, State-Management und modularem Provisioning." },
      3: { degree: "M.Sc. Informatik (Studienleistungen)", institution: "Staatliche Universität", period: "2 Jahre", details: "Masterstudium der Informatik (ohne Abschluss)." },
      4: { degree: "Cisco Networking Academy CCNA2", institution: "Cisco Networking Academy", period: "Zertifiziert", details: "Routing and Switching Essentials — Enterprise-Routing, VLANs und Netzwerkdiagnose." },
      5: { degree: "Cisco Networking Academy CCNA1", institution: "Cisco Networking Academy", period: "Zertifiziert", details: "Introduction to Networks — OSI/TCP-IP-Stack, Subnetting und Ethernet-Switching." },
      6: { degree: "Staatsexamen Informationsingenieurin", institution: "Staatliche Prüfung", period: "Qualifiziert", details: "Berufliche Zulassung als Informationsingenieurin — Note: 110/120." },
      7: { degree: "B.Sc. Informatik", institution: "Staatliche Universität", period: "4 Jahre", details: "Bachelor of Science in Informatik — Abschlussnote: 106/110." },
    },
  },
  pl: {
    profile: {
      headline: "Cloud / DevOps Engineer",
      tagline: "Architektura Multi-Cloud (Azure & AWS) · Kubernetes (AKS/EKS) · Linux Internals · Automatyzacja Python & AI",
      bio: "Inżynier Cloud/DevOps łącząca solidne podstawy inżynierii oprogramowania i systemów Linux z architekturą multi-cloud (Azure i AWS). Specjalistka w zaawansowanej automatyzacji Python — w tym narzędziach Generative AI generujących kod Terraform — orkiestracji Kubernetes (AKS/EKS), optymalizacji pipeline'ów CI/CD i sieci korporacyjnych.",
      location: "Europa (Zdalnie)",
    },
    experiences: {
      1: {
        role: "Cloud Engineering",
        company: "Korporacyjne i Finansowe Platformy Cloud",
        location: "Europa (Zdalnie)",
        period: "Obecnie · 4 lata",
        summary: "Projektowanie bezpiecznych infrastruktur multi-cloud w Azure i AWS, modułowych Landing Zones w Terraform, obserwowalności GitOps oraz automatyzacji Python/AI.",
        highlights: [
          "Architektura Cloud Enterprise: skalowalne platformy w Azure i AWS Landing Zones, Transit Gateway, Virtual WAN, Azure Policy i Key Vault.",
          "Infrastructure as Code i AI: modułowe szablony Terraform oraz narzędzia Python + Generative AI generujące kod Terraform z promptów.",
          "Obserwowalność Kubernetes i GitOps: utrzymanie 3 klastrów Kubernetes HA z Prometheus/Grafana dla setek zespołów przy użyciu FluxCD i Kustomize.",
          "Onboarding Cloud i Kontenery: automatyzacja subskrypcji i Managed Identity w Pythonie; hardening obrazów Docker, Amazon Linux 2 i Alpine.",
        ],
      },
      2: {
        role: "DevOps Engineering",
        company: "Cloud-Native & Site Reliability Engineering",
        location: "Europa (Zdalnie)",
        period: "3 lata",
        summary: "Zarządzanie produkcyjnymi klastrami Kubernetes (AKS/GKE), zaawansowana diagnostyka jądra Linux i węzłów CNI, pipeline'y CI/CD oraz mentoring.",
        highlights: [
          "Platforma Kubernetes: administracja klastrami AKS i GKE w środowiskach Dev/Prod, optymalizacja zasobów i sieci wewnętrznej.",
          "Diagnostyka Linux i Kernel: rozwiązywanie problemów węzłów Ubuntu/Linux za pomocą journalctl, top, cgroups, systemd i iptables.",
          "Specjalistka CI/CD: kompleksowe pipeline'y Azure DevOps do walidacji infrastruktury, budowania kontenerów i wdrożeń zero-downtime.",
          "Niezawodność Danych i Mentoring: strojenie Cassandra DB oraz mentoring młodszych inżynierów w zakresie bezpieczeństwa cloud-native.",
        ],
      },
      3: {
        role: "Software Engineering",
        company: "Platformy Full-Stack, Backend i Systemy Linux",
        location: "Europa (Zdalnie)",
        period: "8 lat",
        summary: "Tworzenie rozproszonych mikroserwisów backendowych, aplikacji webowych full-stack, integracji ERP, automatyzacji AWS AMI oraz zabezpieczonych serwerów Linux.",
        highlights: [
          "Backend i Mikroserwisy: mikroserwisy .NET Core z RabbitMQ i SQL Server, Django REST API, aplikacje Java/Spring oraz moduły Dynamics 365 i Odoo.",
          "Full-Stack i Frontend: responsywne aplikacje webowe w React, Redux, Angular i JavaScript oparte o skalowalne usługi REST.",
          "Infrastruktura i Linux: automatyzacja AWS AMI za pomocą Packera i Ansible; serwery Linux (PostgreSQL, Nginx) i sterowniki jądra.",
          "Agile Leadership: koordynacja procesów Agile w Azure DevOps Boards/Sprints oraz rola Scrum Mastera.",
        ],
      },
    },
    projects: {
      1: {
        title: "Hardened Workstation Engineering (Arch Linux)",
        subtitle: "Środowisko Linux dla SRE/Kontenerów · NVMe 4K LBA · LUKS2 + Btrfs",
        description: "Wydajna stacja robocza Arch Linux zoptymalizowana pod SRE i kontenery, z wyrównaniem NVMe 4K LBA, szyfrowaniem LUKS2, podwoluminami Btrfs z kompresją Zstd, atomowymi snapshotami i lokalnym laboratorium Minikube.",
        architecture_notes: "NVMe 4K LBA • LUKS2 + Btrfs (Zstd + snapshoty) • Minikube + hibernacja",
      },
      2: {
        title: "danisc4rp4 — Lokalna Platforma Edge K3s Zero-Trust",
        subtitle: "Self-Hosted Kubernetes + Cloudflare Tunnel + Flux CD + SOPS + Obserwowalność",
        description: "Lokalny klaster K3s na Apple Silicon wdrożony deklaratywnie przez OpenTofu/Terraform, wystawiony przez Cloudflare Zero Trust Tunnel bez otwierania portów, zarządzany przez Flux CD GitOps z szyfrowaniem SOPS/age oraz Prometheus + Grafana GeoIP.",
        architecture_notes: "K3s (k3d) • Flux CD GitOps • SOPS + age • Cloudflare Tunnel • Next.js SSR + FastAPI + PostgreSQL • Prometheus & Grafana",
      },
      3: {
        title: "Monetise — Asystent Multi-Asset i Auto-Pilot Live",
        subtitle: "Wise FX Live, Trading 212 Live (Akcje EU/USA, Surowce, ETF) i Kraken Pro 24/7",
        description: "Mikroserwis Python FastAPI + PostgreSQL na K3s zintegrowany z Wise API, Trading 212 Live API (automatyczny multi-slot z Trailing Take-Profit) oraz Kraken Pro Spot (zlecenia Maker LIMIT 0.25% na 290+ krypto) ze streamingiem SSE.",
        architecture_notes: "FastAPI AsyncIO • PostgreSQL • SSE • Wise API • Trading 212 Live API • Kraken Pro API • Prometheus",
      },
    },
    skillCategories: {
      1: "Chmura i Sieci",
      2: "Konteneryzacja i GitOps",
      3: "Infrastructure as Code i Automatyzacja AI",
      4: "Systemy Operacyjne i Linux Internals",
      5: "Inżynieria Dysków i Storage",
      6: "Języki",
    },
    skillNames: {
      "Italian — Native": "Włoski — Ojczysty",
      "English — Proficient (C1–C2)": "Angielski — Biegły (C1–C2)",
      "Polish — A2": "Polski — A2",
      "Norwegian — A1": "Norweski — A1",
    },
    educations: {
      1: { degree: "Microsoft Certified: Azure Fundamentals (AZ-900)", institution: "Microsoft", period: "Certyfikat", details: "Oficjalny certyfikat Microsoft z zakresu architektury, bezpieczeństwa i zarządzania Azure." },
      2: { degree: "HashiCorp: Terraform Basics", institution: "HashiCorp", period: "Certyfikat", details: "Podstawy Infrastructure as Code, zarządzania stanem i modułowego provisioningu." },
      3: { degree: "Studia Magisterskie z Informatyki (Zaliczone kursy)", institution: "Uniwersytet Państwowy", period: "2 lata", details: "Studia magisterskie z informatyki (bez dyplomu)." },
      4: { degree: "Cisco Networking Academy CCNA2", institution: "Cisco Networking Academy", period: "Certyfikat", details: "Routing and Switching Essentials — protokoły routingu, sieci VLAN i diagnostyka." },
      5: { degree: "Cisco Networking Academy CCNA1", institution: "Cisco Networking Academy", period: "Certyfikat", details: "Introduction to Networks — stos OSI/TCP-IP, subnetting i przełączanie Ethernet." },
      6: { degree: "Uprawnienia Inżyniera Informacji", institution: "Egzamin Państwowy", period: "Kwalifikacja", details: "Państwowe uprawnienia zawodowe Inżyniera Informacji — Wynik: 110/120." },
      7: { degree: "Licencjat z Informatyki (BSc)", institution: "Uniwersytet Państwowy", period: "4 lata", details: "Studia inżynierskie/licencjackie z informatyki — Ocena końcowa: 106/110." },
    },
  },
  no: {
    profile: {
      headline: "Cloud / DevOps Engineer",
      tagline: "Multi-Cloud-Arkitektur (Azure & AWS) · Kubernetes (AKS/EKS) · Linux Internals · Python- & AI-Automatisering",
      bio: "Cloud/DevOps Engineer som kombinerer sterk bakgrunn innen programvareutvikling og Linux-systemer med multi-cloud-arkitektur (Azure og AWS). Spesialist på avansert Python-automatisering — inkludert generativ AI for å generere strukturert Terraform-kode — Kubernetes-orkestrering (AKS/EKS), CI/CD-pipelines og bedriftsnettverk.",
      location: "Europa (Eksternt)",
    },
    experiences: {
      1: {
        role: "Cloud Engineering",
        company: "Enterprise- & Finansielle Skyplattformer",
        location: "Europa (Eksternt)",
        period: "Nåværende · 4 år",
        summary: "Arkitektur for sikker multi-cloud-infrastruktur i Microsoft Azure og AWS, modulære Terraform Landing Zones, GitOps-observabilitet og Python/AI-automatisering.",
        highlights: [
          "Enterprise Skyarkitektur: skalerbare plattformer på Azure og AWS Landing Zones, Transit Gateway, Virtual WAN, Azure Policy og Key Vault.",
          "Infrastructure as Code & AI: gjenbrukbare Terraform-moduler og Python + Generativ AI-verktøy for å generere Terraform-kode fra prompter.",
          "Kubernetes-Observabilitet & GitOps: drift av 3 høytilgjengelige Kubernetes-klynger med Prometheus/Grafana for hundrevis av team med FluxCD og Kustomize.",
          "Cloud Onboarding & Containere: Python-automatisering av abonnementer og Managed Identity; herding av Docker-, Amazon Linux 2- og Alpine-images.",
        ],
      },
      2: {
        role: "DevOps Engineering",
        company: "Cloud-Native & Site Reliability Engineering",
        location: "Europa (Eksternt)",
        period: "3 år",
        summary: "Drift av produksjonsklynger i Kubernetes (AKS/GKE), dyp Linux-kjerne- og CNI-feilsøking, bedrifts-CI/CD-pipelines og veiledning innen cloud-native.",
        highlights: [
          "Kubernetes-Plattformansvar: forvaltning av AKS- og GKE-klynger i Dev/Prod med optimalisering av ressurser og internt nettverk.",
          "Linux-Node- & Kjernefeilsøking: dybdeanalyse på Ubuntu/Linux-noder med journalctl, top, cgroups, systemd og iptables.",
          "CI/CD-Spesialist: ende-til-ende Azure DevOps-pipelines for infrastrukturvalidering, containerbygg og utrulling uten nedetid.",
          "Datapålitelighet & Mentorskap: optimalisering av Cassandra DB og opplæring av junioringeniører i cloud-native-sikkerhet.",
        ],
      },
      3: {
        role: "Software Engineering",
        company: "Full-Stack-, Backend- & Linux-Systemplattformer",
        location: "Europa (Eksternt)",
        period: "8 år",
        summary: "Utvikling av distribuerte backend-mikrotjenester, full-stack webplattformer, ERP-integrasjoner, AWS AMI-automatisering og herdede on-premise Linux-systemer.",
        highlights: [
          "Backend & Mikrotjenester: .NET Core-mikrotjenester med RabbitMQ og SQL Server, Django REST API-er, Java/Spring-apper og Dynamics 365 / Odoo-moduler.",
          "Full-Stack & Frontend: responsive webapplikasjoner med React, Redux, Angular og JavaScript koblet mot skalerbare REST-tjenester.",
          "Infrastruktur & Linux: automatisert AWS AMI-bygging med Packer og Ansible; herdede Linux-servere (PostgreSQL, Nginx) og kjernedrivere.",
          "Smidig Ledelse: koordinering av smidige leveranser i Azure DevOps Boards/Sprints og rolle som Scrum Master.",
        ],
      },
    },
    projects: {
      1: {
        title: "Hardened Workstation Engineering (Arch Linux)",
        subtitle: "Skreddersydd SRE/Container Linux-miljø · NVMe 4K LBA · LUKS2 + Btrfs",
        description: "Høyytelses Arch Linux-arbeidsstasjon optimalisert for SRE og containere, med NVMe 4K LBA-justering, LUKS2-kryptering, Btrfs-undervolumer med Zstd-komprimering, atomiske snapshots og lokal Minikube-lab.",
        architecture_notes: "NVMe 4K LBA • LUKS2 + Btrfs (Zstd + atomiske snapshots) • Minikube + dvalemodus",
      },
      2: {
        title: "danisc4rp4 — Zero-Trust Lokal K3s Edge-Plattform",
        subtitle: "Selvhostet Kubernetes + Cloudflare Tunnel + Flux CD + SOPS + Observabilitet",
        description: "Lokal Apple Silicon K3s-klynge provisjonert med OpenTofu/Terraform, eksponert via Cloudflare Zero Trust Tunnel uten åpne porter, styrt av Flux CD GitOps med SOPS/age-kryptering og Prometheus + Grafana GeoIP-dashboards.",
        architecture_notes: "K3s (k3d) • Flux CD GitOps • SOPS + age • Cloudflare Tunnel • Next.js SSR + FastAPI + PostgreSQL • Prometheus & Grafana",
      },
      3: {
        title: "Monetise — Multi-Asset Assistent & Live Auto-Pilot",
        subtitle: "Wise FX Live, Trading 212 Live (EU/US-aksjer, Råvarer, ETF) & Kraken Pro 24/7",
        description: "Skybasert Python FastAPI + PostgreSQL-mikrotjeneste på K3s integrert med Wise API, Trading 212 Live API (multi-slot med Trailing Take-Profit) og Kraken Pro Spot (0.25% Maker LIMIT-ordrer på 290+ krypto) med sanntids SSE.",
        architecture_notes: "FastAPI AsyncIO • PostgreSQL • SSE • Wise API • Trading 212 Live API • Kraken Pro API • Prometheus",
      },
    },
    skillCategories: {
      1: "Sky & Nettverk",
      2: "Containerisering & GitOps",
      3: "Infrastructure as Code & AI-Automatisering",
      4: "Operativsystemer & Linux Internals",
      5: "Disk- & Lagringsteknikk",
      6: "Språk",
    },
    skillNames: {
      "Italian — Native": "Italiensk — Morsmål",
      "English — Proficient (C1–C2)": "Engelsk — Flytende (C1–C2)",
      "Polish — A2": "Polsk — A2",
      "Norwegian — A1": "Norsk — A1",
    },
    educations: {
      1: { degree: "Microsoft Certified: Azure Fundamentals (AZ-900)", institution: "Microsoft", period: "Sertifisert", details: "Offisiell Microsoft-sertifisering innen Azure-skykonsepter, arkitektur, sikkerhet og styring." },
      2: { degree: "HashiCorp: Terraform Basics", institution: "HashiCorp", period: "Sertifisert", details: "Grunnleggende Infrastructure as Code, tilstandshåndtering og modulær provisjonering." },
      3: { degree: "Master i Informatikk (Emner)", institution: "Statlig Universitet", period: "2 år", details: "Masterstudier i informatikk (ikke fullført grad)." },
      4: { degree: "Cisco Networking Academy CCNA2", institution: "Cisco Networking Academy", period: "Sertifisert", details: "Routing and Switching Essentials — bedriftsruting, VLAN og nettverksfeilsøking." },
      5: { degree: "Cisco Networking Academy CCNA1", institution: "Cisco Networking Academy", period: "Sertifisert", details: "Introduction to Networks — OSI/TCP-IP, subnetting og Ethernet-svitsjing." },
      6: { degree: "Autorisasjon som Informasjonsingeniør", institution: "Statlig Eksamen", period: "Kvalifisert", details: "Yrkeskvalifikasjon som Informasjonsingeniør — Poengsum: 110/120." },
      7: { degree: "Bachelor i Informatikk (BSc)", institution: "Statlig Universitet", period: "4 år", details: "Bachelorgrad i informatikk — Sluttkarakter: 106/110." },
    },
  },
};

export function localizeProfile(p: Profile, lang: LangCode): Profile {
  const tr = CV_TRANSLATIONS[lang]?.profile;
  if (!tr) return p;
  return { ...p, ...tr };
}

export function localizeExperience(e: Experience, lang: LangCode): Experience {
  const tr = CV_TRANSLATIONS[lang]?.experiences[e.sort_order];
  if (!tr) return e;
  return { ...e, ...tr };
}

export function localizeProject(p: Project, lang: LangCode): Project {
  const tr = CV_TRANSLATIONS[lang]?.projects[p.sort_order];
  if (!tr) return p;
  return { ...p, ...tr };
}

export function localizeSkillGroup(g: SkillGroup, lang: LangCode): SkillGroup {
  const bundle = CV_TRANSLATIONS[lang];
  if (!bundle) return g;
  const cat = bundle.skillCategories[g.sort_order] || g.category;
  const skills = g.skills.map((sk) => ({
    ...sk,
    name: bundle.skillNames[sk.name] || sk.name,
  }));
  return { ...g, category: cat, skills };
}

export function localizeEducation(ed: Education, lang: LangCode): Education {
  const tr = CV_TRANSLATIONS[lang]?.educations[ed.sort_order];
  if (!tr) return ed;
  return { ...ed, ...tr };
}
