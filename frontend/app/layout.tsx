import type { Metadata } from "next";
import "./globals.css";
import { SettingsProvider } from "@/components/settings-provider";
import { THEME_BOOTSTRAP_SCRIPT } from "@/lib/settings";

export const metadata: Metadata = {
  title: "Weave · Reviewable workflow workspace",
  description: "Turn an operational request into a transparent, reviewable multi-agent workflow.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head><script dangerouslySetInnerHTML={{ __html: THEME_BOOTSTRAP_SCRIPT }} /></head>
      <body><SettingsProvider>{children}</SettingsProvider></body>
    </html>
  );
}
