import os from "os";
import { fetchSSRPortfolio } from "@/lib/api";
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
  const initialCV = await fetchSSRPortfolio();
  const webPod = process.env.HOSTNAME || os.hostname();

  return (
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
  );
}
