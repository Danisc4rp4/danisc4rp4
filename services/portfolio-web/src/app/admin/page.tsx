import os from "os";
import { fetchSSRPortfolio } from "@/lib/api";
import { StoreProvider } from "@/components/StoreProvider";
import { AdminStudio } from "@/components/AdminStudio";

export const dynamic = "force-dynamic";

export default async function AdminPage() {
  const initialCV = await fetchSSRPortfolio();
  const webPod = process.env.HOSTNAME || os.hostname();

  return (
    <StoreProvider initialCV={initialCV} webPod={webPod}>
      <AdminStudio />
    </StoreProvider>
  );
}
