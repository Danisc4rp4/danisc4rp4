import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Daniela Scarpa | Cloud Native, Kubernetes & SRE Portfolio",
  description:
    "Live Cloud-Native Portfolio & CV running on K3s with Next.js SSR, Redux granular SSE patching, Python FastAPI, and PostgreSQL.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
