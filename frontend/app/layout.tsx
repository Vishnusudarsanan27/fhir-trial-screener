import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "FHIR Clinical Trial Eligibility & DevSecOps Screener",
  description: "HL7 FHIR R4 Screen-Fail Analyzer, Diversity Monitor, and ClamAV Security Gateway",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
