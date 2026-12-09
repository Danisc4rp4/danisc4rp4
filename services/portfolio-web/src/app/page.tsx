import os from "os";
import { headers } from "next/headers";
import { fetchSSRPortfolio } from "@/lib/api";
import { detectLangFromHeaders } from "@/lib/locale";
import { LanguageProvider } from "@/lib/i18n";
import { StoreProvider } from "@/components/StoreProvider";
import {
  ArchitectureFooter,
  EducationSection,
  ExperienceTimelineSection,
  LiveTelemetryBar,
  ProfileHeroFrame,
  ProjectsShowcaseSection,
  SkillsMatrixSection,
} from "@/components/PortfolioFrames";

export const dynamic = "force-dynamic";

export default async function PortfolioPage() {
  const [initialCV, hdrs] = await Promise.all([fetchSSRPortfolio(), headers()]);
  const webPod = process.env.HOSTNAME || os.hostname();
  const initialLang = detectLangFromHeaders(
    hdrs.get("cf-ipcountry"),
    hdrs.get("accept-language")
  );

  return (
    <LanguageProvider initialLang={initialLang}>
      <StoreProvider initialCV={initialCV} webPod={webPod}>
        <LiveTelemetryBar />
        <main className="container cv-main">
          <ProfileHeroFrame />
          <SkillsMatrixSection />
          <ProjectsShowcaseSection />
          <ExperienceTimelineSection />
          <EducationSection />
        </main>
        <ArchitectureFooter />
      </StoreProvider>
    </LanguageProvider>
  );
}
