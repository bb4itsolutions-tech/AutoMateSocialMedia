export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE || "http://127.0.0.1:8000";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const isFormData = typeof FormData !== "undefined" && init?.body instanceof FormData;
  const headers: Record<string, string> = isFormData
    ? { ...(init?.headers as Record<string, string> | undefined) }
    : {
        "Content-Type": "application/json",
        ...(init?.headers as Record<string, string> | undefined),
      };

  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
    cache: "no-store",
  });

  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      msg = data?.detail || data?.message || msg;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export interface Job {
  id: string;
  instagram_url: string;
  status: string;
  progress?: number;
  error_message?: string | null;
  video_path?: string | null;
  thumbnail_path?: string | null;
  provider_used?: string | null;
  metadata?: {
    ai_title?: string | null;
    ai_description?: string | null;
    ai_tags?: string | null;
    final_title?: string | null;
    final_description?: string | null;
    final_tags?: string | null;
    ig_caption?: string | null;
    ig_username?: string | null;
  } | null;
  youtube_result?: {
    youtube_id?: string | null;
    youtube_url?: string | null;
  } | null;
  ai_title?: string | null;
  ai_description?: string | null;
  ai_tags?: string[] | null;
  youtube_id?: string | null;
  youtube_url?: string | null;
  created_at: string;
}

export interface SelectedEdit {
  source: "creative" | "preview";
  style: string;
  cut_title: string;
  cut_summary?: string;
  lab_applied?: string | null;
  selected_at?: string;
}

export interface LibraryItem {
  ig_username?: string;
  id: string;
  platform?: string;
  folder?: string;
  source?: string;
  title?: string;
  ig_caption?: string;
  video_path?: string;
  media_url?: string;
  thumbnail_url?: string;
  filename?: string;
  part_number?: number | null;
  safety_status?: string;
  safety_reason?: string;
  uploaded_to_youtube?: boolean;
  youtube_url?: string | null;
  created_at?: string;
  selected_edit?: SelectedEdit | null;
}

export interface ScheduleItem {
  ig_username?: string;
  id: string;
  library_item_id: string;
  platform: "instagram" | "youtube";
  status: "scheduled" | "editing" | "uploading" | "uploaded_scheduled" | "failed" | "blocked_review";
  publish_at_iso?: string;
  publish_at_local?: string;
  uploaded_at_local?: string;
  runner_mode?: string;
  title?: string;
  youtube_id?: string;
  youtube_url?: string;
  error?: string | null;
  part_number?: number | null;
  selected_edit?: SelectedEdit | null;
}

export interface SchedulerStatus {
  config: Record<string, any>;
  youtube_connected: boolean;
  today_date?: string;
  tomorrow_date?: string;
  uploads_today: number;
  ig_uploads_today: number;
  yt_uploads_today: number;
  ig_today_scheduled?: number;
  yt_today_scheduled?: number;
  ig_tomorrow_scheduled?: number;
  yt_tomorrow_scheduled?: number;
  daily_limit: number;
  ig_daily_limit: number;
  yt_daily_limit: number;
  ig_units_used: number;
  ig_units_limit: number;
  ig_units_left: number;
  ig_extra_uploads_possible: number;
  yt_units_used: number;
  yt_units_limit: number;
  yt_units_left: number;
  yt_extra_uploads_possible: number;
  pending_count: number;
  completed_count: number;
  failed_count: number;
  library_active_count?: number;
  runner_mode?: string;
  activity?: Record<string, any>;
}

export interface LabReferenceLearning {
  id: string;
  url: string;
  title: string;
  analyzed_at: string;
  hook_technique: string;
  editing_pacing: string;
  effects_detected: string[];
  caption_style: string;
  color_grade: string;
  voice_style: string;
  music_mood: string;
  takeaway: string;
  code_upgrade_idea?: string;
}

export interface LabStagedRules {
  drop_effects: string[];
  boost_effects: string[];
  preferred_vibe: string;
  preferred_caption_style: string;
  notes: string[];
  tested_count: number;
  promoted_at: string | null;
}

export interface LabTestRender {
  id: string;
  filename: string;
  media_url: string;
  source_name: string;
  effects_used: string[];
  caption_style: string;
  created_at: string;
}

export interface DramaLine {
  speaker: string;
  voice_profile: "cute_female" | "warm_female" | "male";
  emotion: string;
  text: string;
  caption_text: string;
  pause_after_sec: number;
}

export interface DramaRender {
  id: string;
  title: string;
  filename: string;
  output_path: string;
  media_url: string;
  language: string;
  music_mood: string;
  duration_sec: number;
  voices_used: string[];
  created_at: string;
  queued_to_yt: boolean;
}

export interface LabState {
  auto_apply_to_autopilot: boolean;
  staged_rules: LabStagedRules;
  reference_learnings: LabReferenceLearning[];
  test_renders: LabTestRender[];
  drama_output_dir: string;
  drama_renders: DramaRender[];
  available_effects: string[];
  available_caption_styles: string[];
  daily_playbook: {
    winning_patterns?: string[];
    avoid_patterns?: string[];
    next_experiments?: string[];
    updated_at?: string;
  };
}

// Jobs & Dashboard
export const getJobs = () => request<Job[]>("/api/jobs");
export const createJob = (instagram_url: string) =>
  request<Job>("/api/jobs", { method: "POST", body: JSON.stringify({ instagram_url }) });
export const confirmJob = (
  jobId: string,
  payload: { title: string; description: string; tags: string[]; privacy_status?: string; channel?: string }
) =>
  request<Job>(`/api/jobs/${encodeURIComponent(jobId)}/confirm`, {
    method: "PUT",
    body: JSON.stringify({
      final_title: payload.title,
      final_description: payload.description,
      final_tags: payload.tags,
      privacy: payload.privacy_status || "public",
      target_channel: payload.channel || "ig",
    }),
  });
export const deleteJob = (jobId: string) =>
  request<void>(`/api/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" });

// Learning
export const getLearningSummary = () => request<Record<string, any>>("/api/learning/summary");
export const runDailyLearning = () => request<Record<string, any>>("/api/learning/daily", { method: "POST" });

// Library & Scheduler
export const getLibrary = () => request<LibraryItem[]>("/api/library");
export const downloadToLibrary = (url: string, account?: string) =>
  request("/api/library/download", { method: "POST", body: JSON.stringify({ urls: [url], account: account || null }) });
export const downloadBatchToLibrary = (urls: string[], account?: string) =>
  request("/api/library/download", { method: "POST", body: JSON.stringify({ urls, account: account || null }) });
export const getLibraryAccounts = () => request<string[]>("/api/library/accounts");
export const sendLibraryToJob = (itemId: string, skipMetadata = false) =>
  request<Job>(`/api/library/${encodeURIComponent(itemId)}/to-job${skipMetadata ? "?skip_metadata=true" : ""}`, { method: "POST" });
export const uploadLibraryNow = (itemId: string) =>
  request(`/api/library/${encodeURIComponent(itemId)}/upload-now`, { method: "POST" });
export const safetyCheckLibraryItem = (itemId: string) =>
  request(`/api/library/${encodeURIComponent(itemId)}/safety-check`, { method: "POST" });
export const cancelScheduledItem = (schedId: string) =>
  request(`/api/library/schedule/${encodeURIComponent(schedId)}`, { method: "DELETE" });
export const scrapeAccountVideos = (account: string, limit = 24) =>
  request<{ account: string; videos: any[] }>("/api/accounts/videos", {
    method: "POST",
    body: JSON.stringify({ account, limit }),
  });
export const browseYouTubeVideos = (channel: string, content_type: "shorts" | "videos" | "all" | "playlist" = "shorts", limit = 24) =>
  request<{ channel: string; videos: any[] }>("/api/accounts/youtube-videos", {
    method: "POST",
    body: JSON.stringify({ channel, content_type, limit }),
  });
export const uploadLocalToLibrary = (file: File, platform: "instagram" | "youtube" = "instagram") => {
  const fd = new FormData();
  fd.append("file", file);
  fd.append("platform", platform);
  return request("/api/library/upload-file", { method: "POST", body: fd });
};
export const deleteLibraryItem = (itemId: string) =>
  request(`/api/library/${encodeURIComponent(itemId)}`, { method: "DELETE" });
export const archiveLibraryItem = (itemId: string) =>
  request<{ archived: string }>(`/api/library/${encodeURIComponent(itemId)}/archive`, { method: "POST" });
export const activateLibraryItem = (itemId: string) =>
  request<{ activated: string; added_to_queue: number }>(`/api/library/${encodeURIComponent(itemId)}/activate`, { method: "POST" });
export const getSchedulerStatus = () => request<SchedulerStatus>("/api/library/schedule/status");
export const getScheduleQueue = () => request<ScheduleItem[]>("/api/library/schedule");
export const updateSchedulerConfig = (updates: Record<string, any>) =>
  request("/api/library/schedule/config", { method: "PUT", body: JSON.stringify(updates) });
export const runSchedulerNow = (platform?: string) =>
  request(`/api/library/schedule/run-now${platform ? `?platform=${encodeURIComponent(platform)}` : ""}`, {
    method: "POST",
  });
export const stopScheduler = (platform?: string) =>
  request("/api/library/schedule/stop", { method: "POST", body: JSON.stringify({ platform: platform || null }) });
export const sortWaitingParts = (platform: string = "youtube") =>
  request("/api/library/schedule/sort-parts", { method: "POST", body: JSON.stringify({ platform }) });
export const rescheduleItem = (schedId: string, new_publish_at_local: string) =>
  request(`/api/library/schedule/${encodeURIComponent(schedId)}/reschedule`, {
    method: "POST",
    body: JSON.stringify({ publish_at_local: new_publish_at_local }),
  });
export const moveScheduledItem = (schedId: string, direction: "up" | "down") =>
  request(`/api/library/schedule/${encodeURIComponent(schedId)}/move`, {
    method: "POST",
    body: JSON.stringify({ direction }),
  });
export const retryScheduledItem = (schedId: string) =>
  request(`/api/library/schedule/${encodeURIComponent(schedId)}/retry`, { method: "POST" });
export const runScheduledItemNow = (schedId: string) =>
  request(`/api/library/schedule/${encodeURIComponent(schedId)}/run-now`, { method: "POST" });
export const safetyDecision = (itemId: string, decision: "approve" | "reject") =>
  request(`/api/library/${encodeURIComponent(itemId)}/safety-decision`, {
    method: "POST",
    body: JSON.stringify({ approved: decision === "approve" }),
  });

// Settings & YouTube
export const getSettings = () => request<Record<string, any>>("/api/settings");
export const updateSettings = (payload: Record<string, any>) =>
  request<Record<string, any>>("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
export const getYouTubeStatus = (channel?: string) =>
  request<Record<string, any>>(`/api/youtube/status${channel ? `?channel=${encodeURIComponent(channel)}` : ""}`);
export const disconnectYouTube = (channel?: string) =>
  request<void>(`/api/youtube/disconnect${channel ? `?channel=${encodeURIComponent(channel)}` : ""}`, {
    method: "DELETE",
  });

// Lab
export const getLabState = () => request<LabState>("/api/lab/state");
export const syncDailyIntoLab = () => request<LabState>("/api/lab/sync-daily", { method: "POST" });
export const updateLabRules = (payload: {
  auto_apply_to_autopilot?: boolean;
  drop_effects?: string[];
  boost_effects?: string[];
  preferred_vibe?: string;
  preferred_caption_style?: string;
  drama_output_dir?: string;
  notes?: string[];
}) => request<LabState>("/api/lab/rules", { method: "POST", body: JSON.stringify(payload) });
export const analyzeLabReferenceUrl = (url: string, applyToLabRules = true) =>
  request<{ entry: LabReferenceLearning; state: LabState }>("/api/lab/analyze-url", {
    method: "POST",
    body: JSON.stringify({ url, apply_to_lab_rules: applyToLabRules }),
  });
export const runLabTestRender = (videoPath?: string) =>
  request<{ render: LabTestRender; state: LabState }>("/api/lab/test-render", {
    method: "POST",
    body: JSON.stringify({ video_path: videoPath || null }),
  });
export const generateDramaScript = (payload: {
  topic: string;
  language: "telugu" | "hindi" | "english";
  duration_sec: number;
}) =>
  request<{ title: string; music_mood: string; language: string; lines: DramaLine[] }>("/api/lab/drama/script", {
    method: "POST",
    body: JSON.stringify(payload),
  });
export const renderDramaMovie = (payload: {
  title: string;
  lines: DramaLine[];
  language: "telugu" | "hindi" | "english";
  music_mood: string;
  source_video_path?: string;
  output_dir?: string;
}) => request<{ drama: DramaRender; state: LabState }>("/api/lab/drama/render", { method: "POST", body: JSON.stringify(payload) });
export const queueDramaToYouTube = (dramaId: string) =>
  request<{ queued: boolean; added_to_queue: number; drama: DramaRender; state: LabState }>("/api/lab/drama/queue-yt", {
    method: "POST",
    body: JSON.stringify({ drama_id: dramaId }),
  });

export interface LabVoicePreset {
  id: string;
  label: string;
}

export interface YouTubePackageResult {
  title: string;
  description: string;
  tags: string[];
  banner_text: string;
  banner_style: string;
  subscribe_enabled: boolean;
  subscribe_text: string;
  subscribe_at_sec: number;
  model_used?: string;
}

export const getLabVoices = () =>
  request<Record<string, LabVoicePreset[]>>("/api/lab/voices");

export const generateYouTubeLabScript = (payload: {
  topic?: string;
  language?: string;
  duration_sec?: number;
  current_script?: string;
  edit_instruction?: string;
  beats?: LabScriptBeat[];
  tone?: string;
}) =>
  request<{ script: string; hook: string; beats?: LabScriptBeat[]; model_used?: string }>("/api/lab/youtube/script", {
    method: "POST",
    body: JSON.stringify(payload),
  });

export const generateLabVoice = (payload: {
  text: string;
  voice: string;
  rate: number;
  pitch: number;
  volume_db?: number;
  cuteness?: number;
  allow_edge_fallback?: boolean;
  language?: string;
  target_duration_sec?: number;
  auto_fit_to_video?: boolean;
  beats?: LabScriptBeat[];
  use_whisper_sync?: boolean;
}) =>
  request<{
    audio_url: string;
    audio_path: string;
    audio_duration_sec?: number;
    max_gap_sec?: number;
    aligned_to_scenes?: boolean;
    sync_method?: string;
    voice: string;
    engine?: string;
    tts_model?: string;
    api_key_label?: string;
    fallback_used?: boolean;
    fallback_reason?: string | null;
    rate: number;
    pitch: number;
    volume_db?: number;
    cuteness?: number;
  }>(
    "/api/lab/voice/generate",
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );

export const uploadYouTubeLabVideo = async (file: File) => {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${API_BASE}/api/lab/youtube/upload-video`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || "Video upload failed");
  }
  return res.json() as Promise<{ video_path: string; video_url: string; filename: string; duration_sec?: number }>;
};

export const downloadYouTubeLabVideo = (url: string) =>
  request<{ video_path: string; video_url: string; filename: string; duration_sec?: number }>("/api/lab/youtube/download-video", {
    method: "POST",
    body: JSON.stringify({ url }),
  });

export interface LabScriptBeat {
  beat: number;
  start_sec: number;
  end_sec: number;
  cut_type?: string;
  characters?: string;
  emotion?: string;
  visual_summary?: string;
  narration: string;
  target_words?: number;
  word_count?: number;
}

export interface LabStoryOverview {
  theme?: string;
  story_arc?: string;
  characters?: string[];
  overall_mood?: string;
  hook_angle?: string;
  original_audio_notes?: string;
}

export const generateScriptFromVideo = (payload: {
  video_path: string;
  language?: string;
  duration_sec?: number;
  instruction?: string;
  tone?: string;
  use_keyframes?: boolean;
}) =>
  request<{
    script: string;
    hook: string;
    story_overview?: LabStoryOverview;
    beats?: LabScriptBeat[];
    model_used?: string;
    api_key_label?: string;
    video_duration_sec?: number;
    target_words?: number;
    word_count?: number;
    estimated_voice_sec?: number;
    scenes_count?: number;
  }>("/api/lab/youtube/script-from-video", {
    method: "POST",
    body: JSON.stringify(payload),
  });

export const generateYouTubePackage = (payload: {
  script_text: string;
  topic?: string;
  language?: string;
  instruction?: string;
  section?: string;
}) =>
  request<YouTubePackageResult>("/api/lab/youtube/package", {
    method: "POST",
    body: JSON.stringify(payload),
  });

export const renderYouTubeLabPreview = (payload: {
  audio_path?: string;
  script_text?: string;
  voice?: string;
  rate?: number;
  pitch?: number;
  volume_db?: number;
  cuteness?: number;
  banner_text?: string;
  subscribe_enabled?: boolean;
  subscribe_text?: string;
  source_video_path?: string;
}) =>
  request<{ video_url: string; video_path: string }>("/api/lab/youtube/render", {
    method: "POST",
    body: JSON.stringify(payload),
  });

export const getProviders = () => request<Array<{ provider: string; daily_limit: number; used_today: number }>>("/api/providers");
export const motionStyles = {
  edit_engine: "Smart Director (No Gemini)",
  kinetic_text: "Kinetic Typography (Speech)",
  auto_director: "Auto Director",
  luxury_fashion: "Luxury Fashion",
  orbit_3d: "3D Gallery",
  music_video: "Music Video",
};
export type MotionStyle = keyof typeof motionStyles;
export type PreviewScene = {
  start: number;
  end: number;
  accent_at?: number;
  peak?: number | null;
  effect?: string;
  name: string;
  cue: string;
};
export type IGProfile = {
  id: string; name: string; duration: number; bpm: number | null; active: boolean;
  learned_count?: number; visual_only?: boolean; review?: string;
  events: Array<{ at: number; name: string; effect: string; span: number; offset: number }>;
};
type IGRender = { url: string; reason: string; scenes: PreviewScene[] };
export type IGComparison = { score: number; eligible: boolean; baseline: IGRender; adapted: IGRender };
const referencesPath = "/api/lab/instagram";
export const listIGReferences = () => request<{profiles: IGProfile[]; threshold: number}>(referencesPath);
export const learnIGLink = (url: string, autoApply: boolean) => request<IGProfile>(referencesPath + "/link", {
  method: "POST", body: JSON.stringify({ url, auto_apply: autoApply }),
});
export const analyzeIGReference = (file: File) => {
  const body = new FormData();
  body.append("file", file);
  return request<IGProfile>(referencesPath, { method: "POST", body });
};
export const activateIGReference = (key: string, active: boolean) =>
  request<IGProfile>(referencesPath + "/" + encodeURIComponent(key), { method: "PUT", body: JSON.stringify({active}) });
export const compareIGReference = (key: string, item: string) =>
  request<IGComparison>(referencesPath + "/" + encodeURIComponent(key) + "/compare/" + encodeURIComponent(item), {method: "POST"});

export type IGLearnedTechnique = {
  id: string;
  name?: string;
  start?: number;
  end?: number;
  look?: string;
  needs?: string[];
  when?: {
    framing?: string;
    motion?: string;
    needs_face?: boolean;
    min_len?: number;
  };
  length?: number;
  not_possible?: string | null;
  approved: boolean;
  approved_sha?: string;
};
export type IGTechniqueLearnResponse = {
  techniques: IGLearnedTechnique[];
  result?: { learned: string[]; skipped: string[]; failed: string[] };
};
const techniquesPath = referencesPath + "/techniques";
export const listIGTechniques = () => request<{ techniques: IGLearnedTechnique[] }>(techniquesPath);
export const learnIGTechniquesFromFile = (file: File) => {
  const body = new FormData();
  body.append("file", file);
  return request<IGTechniqueLearnResponse>(techniquesPath, { method: "POST", body });
};
export const learnIGTechniquesFromLink = (url: string) =>
  request<IGTechniqueLearnResponse>(techniquesPath + "/link", {
    method: "POST",
    body: JSON.stringify({ url }),
  });
export const getIGTechniqueCode = (key: string) =>
  request<{ code: string }>(techniquesPath + "/" + encodeURIComponent(key) + "/code");
export const approveIGTechnique = (key: string) =>
  request<{ techniques: IGLearnedTechnique[] }>(techniquesPath + "/" + encodeURIComponent(key) + "/approve", {
    method: "POST",
  });
export const deleteIGTechnique = (key: string) =>
  request<{ techniques: IGLearnedTechnique[] }>(techniquesPath + "/" + encodeURIComponent(key), {
    method: "DELETE",
  });
export const previewIGTechnique = (key: string, item: string) =>
  request<{ id: string; item_id: string; url: string }>(
    techniquesPath + "/" + encodeURIComponent(key) + "/preview/" + encodeURIComponent(item),
    { method: "POST" }
  );
export type PreviewResult = {
    cut_title?: string;
    cut_summary?: string;
    lab_applied?: string | null;
    selected_for_schedule?: boolean;
    hook_text?: string;
    review_status?: string | null;
    review_detail?: string | null;
    applied_style?: string | null;
    item_id: string;
    preview_url: string;
    technique?: string;
    palette?: string;
    badge_text?: string;
    adds_duration_sec?: number;
    beat_times?: number[];
    scenes?: PreviewScene[];
    reason?: string;
};
export const creativePreviews = (id: string, generate = false) =>
  request<PreviewResult[]>("/api/library/" + encodeURIComponent(id) + "/creative-previews", {
    method: generate ? "POST" : "GET",
  });
export const previewEditLibraryItem = (itemId: string, style?: MotionStyle, refrain = "") =>
  request<PreviewResult>(`/api/library/${encodeURIComponent(itemId)}/preview-edit${style ? "?style=" + style + "&refrain=" + encodeURIComponent(refrain) : ""}`, { method: "POST" });
export const selectLibraryEdit = (
  itemId: string,
  payload: {
    source: "creative" | "preview";
    style: string;
    cut_title?: string;
    cut_summary?: string;
  }
) =>
  request<{
    item_id: string;
    selected_edit: SelectedEdit;
    queued: boolean;
    scheduled_slot?: string | null;
  }>(`/api/library/${encodeURIComponent(itemId)}/select-edit`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
export const clearLibraryEdit = (itemId: string) =>
  request<{ item_id: string; selected_edit: null }>(
    `/api/library/${encodeURIComponent(itemId)}/select-edit`,
    { method: "DELETE" }
  );
export const aiEditJob = (
  jobId: string,
  payload: {
    vibe?: string;
    generate_thumbnail?: boolean;
    hook_text_override?: string;
    render_hook_banner?: boolean;
    subscribe_cta?: boolean;
    subscribe_text?: string;
    captions_enabled?: boolean;
    caption_mode?: string;
  }
) =>
  request<Job>(`/api/jobs/${encodeURIComponent(jobId)}/ai-edit`, { method: "POST", body: JSON.stringify(payload) });
export const captionsJob = (jobId: string, payload: { caption_mode?: string; caption_style?: string }) =>
  request<Job>(`/api/jobs/${encodeURIComponent(jobId)}/captions`, { method: "POST", body: JSON.stringify(payload) });
export const subscribeCtaJob = (jobId: string, subscribe_text = "Subscribe for more") =>
  request<Job>(`/api/jobs/${encodeURIComponent(jobId)}/subscribe-cta`, { method: "POST", body: JSON.stringify({ subscribe_text }) });
export const overlayJob = (jobId: string, payload: { text: string; position?: "top" | "center" | "bottom"; style?: "dark" | "light" | "gradient"; font_size?: number }) =>
  request<Job>(`/api/jobs/${encodeURIComponent(jobId)}/overlay`, { method: "POST", body: JSON.stringify(payload) });
export const suggestHookJob = (jobId: string) =>
  request<{ hook_text: string }>(`/api/jobs/${encodeURIComponent(jobId)}/suggest-hook`, { method: "POST" });
export const batchCreateJobs = (urls: string[]) =>
  request<Job[]>("/api/jobs/batch", { method: "POST", body: JSON.stringify({ urls }) });
export const stopJob = (jobId: string) =>
  request<Job>(`/api/jobs/${encodeURIComponent(jobId)}/stop`, { method: "POST" });
export const reopenJob = (jobId: string) =>
  request<Job>(`/api/jobs/${encodeURIComponent(jobId)}/reopen`, { method: "POST" });
export const narrateScriptJob = (
  jobId: string,
  payload: { language?: string; caption_script?: string; tone?: string }
) =>
  request<{
    hook_headline?: string;
    series_context?: string;
    suggested_voice_profile?: string;
    music_mood?: string;
    music_bpm?: number;
    thumbnail_timestamp?: number;
    duration?: number;
    model?: string;
    api_key_label?: string;
    short_warning?: string | null;
    beats: Array<{
      beat: number;
      start_sec: number;
      end_sec: number;
      speaker: string;
      characters?: string;
      emotion?: string;
      visual?: string;
      narration: string;
      caption_text: string;
    }>;
  }>(`/api/jobs/${encodeURIComponent(jobId)}/narrate-script`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
export const narrateJob = (
  jobId: string,
  payload: {
    language?: string;
    caption_script?: string;
    tone?: string;
    voice_profile?: string;
    include_captions?: boolean;
    clean_2d_hook?: boolean;
    show_progress_bar?: boolean;
    include_subscribe_cta?: boolean;
    subscribe_text?: string;
    hook_headline?: string;
    series_context?: string;
    music_mood?: string;
    music_bpm?: number;
    thumbnail_timestamp?: number;
    rate?: number;
    pitch?: number;
    volume_db?: number;
    cuteness?: number;
    allow_edge_fallback?: boolean;
    use_whisper_sync?: boolean;
    custom_beats?: any[];
  }
) => request<any>(`/api/jobs/${encodeURIComponent(jobId)}/narrate`, { method: "POST", body: JSON.stringify(payload) });
export const speedJob = (jobId: string, speed: number) =>
  request<Job>(`/api/jobs/${encodeURIComponent(jobId)}/speed`, { method: "POST", body: JSON.stringify({ speed }) });
export const regenerateJobMetadata = (jobId: string, narration_language?: string) =>
  request<{ job: Job; hook_text?: string }>(`/api/jobs/${encodeURIComponent(jobId)}/regenerate-metadata`, {
    method: "POST",
    body: JSON.stringify({ narration_language: narration_language || null }),
  });
export const syncLearningStats = () =>
  request<Record<string, any>>("/api/learning/sync", { method: "POST" });
export const researchNiche = (niche: string) =>
  request<Record<string, any>>("/api/learning/niche", { method: "POST", body: JSON.stringify({ niche }) });

export interface GeminiQuotaSlot {
  slot: string;
  label: string;
  configured: boolean;
  enabled: boolean;
  masked: string;
  tts_25_used: number;
  tts_25_limit: number;
  tts_25_remaining?: number;
  tts_25_exhausted: boolean;
  tts_31_used?: number;
  tts_31_limit?: number;
  tts_31_remaining?: number;
  tts_31_exhausted?: boolean;
  tts_total_today: number;
  script_calls_today: number;
  exhausted_models: string[];
  cooldown_sec: number;
}

export interface GeminiQuotaStatus {
  date: string;
  gemini_enabled: boolean;
  slots: GeminiQuotaSlot[];
  fallback_chain?: string[];
  last_active: {
    slot: string;
    label: string;
    model: string;
    kind: string;
    at: string;
  } | null;
}

export const getGeminiQuota = (clearCooldowns = false) =>
  request<GeminiQuotaStatus>(
    `/api/settings/gemini-quota${clearCooldowns ? "?clear_cooldowns=true" : ""}`
  );

// Lab Self-Improvement Evaluator
export const getLabEvalVideos = (useCachedBeats = true, runJudge = false) =>
  request<{
    videos: Array<{ name: string; stem: string; duration_sec: number; size_mb: number; has_cached_beats: boolean }>;
    config: Record<string, any>;
    live_promoted: Record<string, any> | null;
    estimate: { videos: number; script_calls: number; tts_calls: number; judge_calls: number; total_calls: number; used_today: number; daily_limit: number };
  }>(`/api/lab/eval/videos?use_cached_beats=${useCachedBeats}&run_judge=${runJudge}`);

export const runLabEval = (payload: {
  video_names?: string[];
  run_name?: string;
  language?: string;
  caption_script?: string;
  tone?: string;
  voice_profile?: string;
  use_cached_beats?: boolean;
  run_judge?: boolean;
  config_override?: Record<string, any>;
}) => request<any>("/api/lab/eval/run", { method: "POST", body: JSON.stringify(payload) });

export const getLabEvalRuns = () => request<any[]>("/api/lab/eval/runs");
export const compareLabEvalRuns = (a: string, b: string) =>
  request<any>(`/api/lab/eval/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`);
export const rateLabEvalRun = (run_id: string, rating: number, note = "") =>
  request<any>("/api/lab/eval/rate", { method: "POST", body: JSON.stringify({ run_id, rating, note }) });
export const promoteLabEvalRun = (run_id: string) =>
  request<any>("/api/lab/eval/promote", { method: "POST", body: JSON.stringify({ run_id }) });
export const rollbackLabEval = () =>
  request<any>("/api/lab/eval/rollback", { method: "POST" });
