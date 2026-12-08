import type { Metadata } from "next";
import "@fontsource/instrument-sans/400.css";
import "@fontsource/instrument-sans/500.css";
import "@fontsource/instrument-sans/600.css";
import "@fontsource/instrument-sans/700.css";
import "@fontsource/b612/700.css";
import { SiteHeader } from "@/components/SiteHeader";
import "./globals.css";

export const metadata: Metadata = {
  title: "Layover",
  description:
    "Demonstração de um agente de atendimento de uma companhia aérea fictícia, baseado na Resolução 400 da ANAC.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="pt-BR">
      <body className="min-h-screen bg-fundo text-tinta antialiased">
        <SiteHeader />
        {children}
      </body>
    </html>
  );
}
