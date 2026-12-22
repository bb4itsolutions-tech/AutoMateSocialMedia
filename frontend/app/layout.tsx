import type { Metadata } from "next";
import "./globals.css";
import { SidebarNav } from "@/components/sidebar-nav";
import { TopBar } from "@/components/top-bar";
import { Toaster } from "@/components/ui/toaster";

export const metadata: Metadata = {
  title: "Insta2Tube — Instagram to YouTube AI Automation",
  description:
    "Download Instagram Reels and Posts, generate YouTube metadata with Gemini AI, and publish with real-time pipeline tracking.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark">
      <body className="min-h-screen bg-slate-950 font-sans text-slate-100 antialiased">
        <div className="pointer-events-none fixed inset-0 -z-10 overflow-hidden">
          <div className="absolute -top-40 -left-24 h-[520px] w-[520px] rounded-full bg-purple-600/15 blur-[130px]" />
          <div className="absolute top-1/3 -right-32 h-[480px] w-[480px] rounded-full bg-blue-600/15 blur-[130px]" />
          <div className="absolute -bottom-48 left-1/3 h-[420px] w-[420px] rounded-full bg-indigo-600/10 blur-[120px]" />
        </div>

        <SidebarNav />

        <div className="lg:pl-56">
          <TopBar />
          <main className="min-h-[calc(100vh-3rem)] w-full px-4 py-4 sm:px-5 lg:px-6">
            {children}
          </main>
        </div>

        <Toaster />
      </body>
    </html>
  );
}
