import type { Metadata } from "next";
import "./globals.css";
import { WorkspaceProvider } from "@/components/workspace";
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
      <body suppressHydrationWarning className="min-h-screen bg-slate-950 font-sans text-slate-100 antialiased">
        <WorkspaceProvider>
          <SidebarNav />
          <div className="lg:pl-56">
            <TopBar />
            <main className="mx-auto min-h-[calc(100vh-4rem)] w-full max-w-[1600px] px-4 pb-12 pt-5 sm:px-6 lg:px-7 xl:px-9 xl:pt-7">
              {children}
            </main>
          </div>
        </WorkspaceProvider>
        <Toaster />
      </body>
    </html>
  );
}
