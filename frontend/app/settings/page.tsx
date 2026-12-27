"use client";

import * as React from "react";
import { Save, Youtube, Unlink } from "lucide-react";
import { API_BASE, disconnectYouTube, getSettings, getYouTubeStatus, updateSettings } from "@/lib/api";
import { useToast } from "@/hooks/use-toast";

export default function SettingsPage() {
  const { toast } = useToast();
  const [settings, setSettings] = React.useState<Record<string, any>>({});
  const [ytIg, setYtIg] = React.useState<Record<string, any> | null>(null);
  const [yt2d, setYt2d] = React.useState<Record<string, any> | null>(null);
  const [saving, setSaving] = React.useState(false);

  const load = React.useCallback(async () => {
    try {
      const [s, connections] = await Promise.all([
        getSettings(),
        getYouTubeStatus().catch(() => null),
      ]);
      setSettings(s);
      setYtIg(connections?.channels?.ig ?? null);
      setYt2d(connections?.channels?.youtube_2d ?? null);
    } catch {
      // ignore
    }
  }, []);

  React.useEffect(() => {
    load();
  }, [load]);

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    try {
      await updateSettings(settings);
      toast({ title: "Settings saved" });
      load();
    } catch (err) {
      toast({ title: "Save failed", description: err instanceof Error ? err.message : "Error", variant: "destructive" });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="w-full space-y-4">
      <div className="pb-1">
        <h1 className="page-title">Settings</h1>
        <p className="mt-1.5 text-sm text-slate-400">Manage your YouTube channels, AI providers and download tools.</p>
      </div>

      {/* YouTube Channel Connections */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {[
          { key: "ig", label: "Channel 1 (Instagram Reels)", status: ytIg },
          { key: "youtube_2d", label: "Channel 2 (YouTube 2D Studio)", status: yt2d },
        ].map((ch) => (
          <div key={ch.key} className="glass-card rounded-2xl p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-sm font-semibold text-white flex items-center gap-2">
                <Youtube className="h-4 w-4 text-red-400" /> {ch.label}
              </div>
              <span
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                  ch.status?.connected ? "bg-emerald-500/20 text-emerald-300" : "bg-amber-500/20 text-amber-300"
                }`}
              >
                {ch.status?.connected ? ch.status.channel_name || "Connected" : "Not Connected"}
              </span>
            </div>
            {ch.key === "ig" && ch.status?.connected && (
              <div className="space-y-2 rounded-xl bg-white/5 p-3 text-xs text-slate-300">
                <div className="font-semibold text-white">Auto Director · Retention learning</div>
                <p>Compare the first week of watch time for similar Shorts. This uses separate read-only access.</p>
                <a className="inline-block font-medium text-purple-300 hover:underline" target="_blank" rel="noreferrer"
                  href={API_BASE + "/api/youtube/auth?channel=ig&analytics=true"}>
                  {ch.status.analytics ? "Reconnect YouTube Analytics" : "Connect YouTube Analytics"}
                </a>
              </div>
            )}
            <div className="flex gap-2">
              <a
                href={`${API_BASE}/api/youtube/auth?channel=${ch.key}`}
                className="rounded-full bg-white px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-slate-200"
              >
                {ch.status?.connected ? "Reconnect OAuth" : "Connect YouTube"}
              </a>
              {ch.status?.connected && (
                <button
                  type="button"
                  onClick={async () => {
                    await disconnectYouTube(ch.key);
                    toast({ title: `Disconnected ${ch.label}` });
                    load();
                  }}
                  className="inline-flex items-center gap-1 rounded-full bg-rose-500/20 px-4 py-2 text-xs font-semibold text-rose-200"
                >
                  <Unlink className="h-3.5 w-3.5" /> Disconnect
                </button>
              )}
            </div>
          </div>
        ))}
      </div>

      <form onSubmit={handleSave} className="space-y-4">
        {/* Gemini Multi-Key Pool */}
        <div className="glass-card rounded-2xl p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-white">Gemini AI &amp; Multi-Key Pool</h2>
            <label className="inline-flex items-center gap-2 text-xs text-slate-300">
              <input
                type="checkbox"
                checked={Boolean(settings.gemini_enabled ?? true)}
                onChange={(e) => setSettings({ ...settings, gemini_enabled: e.target.checked })}
              />
              Gemini Enabled
            </label>
          </div>
          <div className="rounded-xl border border-purple-400/20 bg-purple-500/5 p-4 text-sm">
            <label className="flex items-center gap-2 font-semibold">
              <input type="checkbox" checked={!!settings.gemini_reel_review}
                onChange={e => setSettings({ ...settings, gemini_reel_review: e.target.checked })}/>
              Gemini scene review for Auto Director
            </label>
            <p className="mt-2 text-xs leading-5 text-slate-300">
              Sends up to 32 small frames and timing data per Reel to Gemini 3.1 Flash-Lite, including Auto Director previews.
              Audio stays local. {settings.gemini_review_slot ? `Only Key ${settings.gemini_review_slot} can review scenes.` : "No verified key is active."} Quota errors use local editing.
              Keep billing off for the linked project in Google AI Studio. Changing the key will pause cloud review.
              Paid projects may incur charges. Google may use free-tier inputs to improve its products.{" "}
              <a className="text-purple-300 underline" target="_blank" rel="noreferrer"
                href="https://ai.google.dev/gemini-api/docs/pricing">Check terms and pricing</a>
            </p>
            {settings.gemini_reel_review && (!settings.gemini_enabled || !settings.gemini_review_slot || !settings[`gemini_api_key_${settings.gemini_review_slot}_enabled`]) &&
              <p className="mt-2 text-xs text-amber-300">Local editing only until Gemini and the verified key are active.</p>}
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {[
              { field: "gemini_api_key", toggle: "gemini_api_key_1_enabled", label: "Gemini API Key 1" },
              { field: "gemini_api_key_2", toggle: "gemini_api_key_2_enabled", label: "Gemini API Key 2" },
              { field: "gemini_api_key_3", toggle: "gemini_api_key_3_enabled", label: "Gemini API Key 3" },
            ].map((k) => (
              <div key={k.field} className="space-y-1.5">
                <div className="flex items-center justify-between text-xs text-slate-300">
                  <span>{k.label}</span>
                  <label className="inline-flex items-center gap-1 text-[11px]">
                    <input
                      type="checkbox"
                      checked={Boolean(settings[k.toggle] ?? true)}
                      onChange={(e) => setSettings({ ...settings, [k.toggle]: e.target.checked })}
                    />
                    Active
                  </label>
                </div>
                <input
                  type="password"
                  value={settings[k.field] || ""}
                  onChange={(e) => setSettings({ ...settings, [k.field]: e.target.value })}
                  className="w-full rounded-xl border border-white/10 bg-slate-950 px-3 py-2 text-xs text-white"
                />
              </div>
            ))}
            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-slate-300">Extra Gemini Keys (comma-separated)</span>
              <input
                type="password"
                value={settings.gemini_api_keys || ""}
                onChange={(e) => setSettings({ ...settings, gemini_api_keys: e.target.value })}
                className="w-full rounded-xl border border-white/10 bg-slate-950 px-3 py-2 text-xs text-white"
              />
            </label>
          </div>
        </div>

        {/* Fallback AI Providers & Downloaders */}
        <div className="glass-card rounded-2xl p-4 space-y-3">
          <h2 className="text-base font-semibold text-white">AI Providers, Downloaders &amp; OAuth Credentials</h2>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-slate-300">Metadata AI Provider</span>
              <select
                value={settings.metadata_ai_provider || "auto"}
                onChange={(e) => setSettings({ ...settings, metadata_ai_provider: e.target.value })}
                className="w-full rounded-xl border border-white/10 bg-slate-950 px-3 py-2 text-xs text-white"
              >
                <option value="auto">Auto (Gemini → Groq → OpenRouter)</option>
                <option value="gemini">Gemini</option>
                <option value="groq">Groq</option>
                <option value="openrouter">OpenRouter</option>
                <option value="xai">xAI</option>
                <option value="ollama">Ollama (Local)</option>
              </select>
            </label>
            {[
              { field: "groq_api_key", label: "Groq API Key", type: "password" },
              { field: "openrouter_api_key", label: "OpenRouter API Key", type: "password" },
              { field: "xai_api_key", label: "xAI API Key", type: "password" },
              { field: "ollama_base_url", label: "Ollama Base URL", type: "text" },
              { field: "ollama_model", label: "Ollama Model", type: "text" },
              { field: "apify_api_token", label: "Apify API Token", type: "password" },
              { field: "brightdata_api_token", label: "BrightData API Token", type: "password" },
              { field: "instagram_session_id", label: "Instagram Session ID", type: "password" },
              { field: "fastdl_mcp_endpoint", label: "FastDL MCP Endpoint", type: "text" },
              { field: "youtube_client_id", label: "YouTube Client ID (Ch 1)", type: "text" },
              { field: "youtube_client_secret", label: "YouTube Client Secret (Ch 1)", type: "password" },
              { field: "youtube_client_id_2", label: "YouTube Client ID 2 (Ch 2)", type: "text" },
              { field: "youtube_client_secret_2", label: "YouTube Client Secret 2 (Ch 2)", type: "password" },
            ].map((item) => (
              <label key={item.field} className="block space-y-1.5">
                <span className="text-xs font-medium text-slate-300">{item.label}</span>
                <input
                  type={item.type}
                  value={settings[item.field] || ""}
                  onChange={(e) => setSettings({ ...settings, [item.field]: e.target.value })}
                  className="w-full rounded-xl border border-white/10 bg-slate-950 px-3 py-2 text-xs text-white"
                />
              </label>
            ))}
          </div>
          <button
            type="submit"
            disabled={saving}
            className="inline-flex items-center gap-2 rounded-full bg-white px-5 py-2 text-xs font-semibold text-slate-950 hover:bg-slate-200"
          >
            <Save className="h-3.5 w-3.5" /> {saving ? "Saving..." : "Save All Settings"}
          </button>
        </div>
      </form>
    </div>
  );
}
