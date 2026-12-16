import { callable } from "@decky/api";
import type { ActiveGameInfo, AnswerProviderId, PluginSettingsData, TipData, VoiceStatePayload } from "./types";

export const getSettings = callable<[], PluginSettingsData>("get_settings");
export const saveSettings = callable<[PluginSettingsData], { ok: boolean }>("save_settings");

export const saveAndVerifyProviderKey = callable<
  [string, string],
  {
    ok: boolean;
    provider?: AnswerProviderId;
    key_masked?: string;
    provider_status?: PluginSettingsData["provider_status"];
    active_answer_provider?: AnswerProviderId;
    error?: string;
  }
>("save_and_verify_provider_key");
export const clearProviderKey = callable<
  [string],
  {
    ok: boolean;
    provider?: AnswerProviderId;
    provider_status?: PluginSettingsData["provider_status"];
    active_answer_provider?: AnswerProviderId;
  }
>("clear_provider_key");

export const saveAndVerifyApiKey = callable<
  [string],
  { ok: boolean; key_masked?: string; error?: string }
>("save_and_verify_api_key");
export const clearApiKey = callable<[], { ok: boolean }>("clear_api_key");

export const startWifiKeyReceiver = callable<
  [string?],
  { ok: boolean; provider?: AnswerProviderId; url?: string; pin?: string; qr_rows?: string[]; expires_in_sec?: number; error?: string }
>("start_wifi_key_receiver");
export const stopWifiKeyReceiver = callable<[], { ok: boolean }>("stop_wifi_key_receiver");
export const getWifiReceiverStatus = callable<
  [],
  {
    active: boolean;
    provider?: AnswerProviderId;
    url: string;
    pin: string;
    qr_rows?: string[];
    last_result: string;
    has_api_key: boolean;
    key_masked: string;
  }
>("get_wifi_receiver_status");

export const detectActiveGame = callable<[string, number, string], ActiveGameInfo>("detect_active_game");

export const startNativeVoiceCapture = callable<
  [boolean?],
  { ok: boolean; backend?: string; fallback_web?: boolean; error?: string }
>("start_native_voice_capture");
export const captureCleanScreenSnapshot = callable<[], { ok?: boolean; captured?: boolean }>(
  "capture_clean_screen_snapshot"
);
export const resetNativeVoiceCapture = callable<
  [],
  { ok: boolean; backend?: string; fallback_web?: boolean; error?: string }
>("reset_native_voice_capture");
export const stopAndTranscribeNative = callable<
  [boolean?],
  { ok?: boolean; transcript?: string; needs_vision?: boolean; needs_web_search?: boolean; needs_audio_fallback?: boolean; error?: string; can_retry_last?: boolean }
>("stop_and_transcribe_native");
export const prepareWebVoiceAssist = callable<
  [string, string, string, boolean?],
  { ok?: boolean; transcript?: string; needs_vision?: boolean; needs_web_search?: boolean; needs_audio_fallback?: boolean; error?: string; can_retry_last?: boolean }
>("prepare_web_voice_assist");
export const completeVoiceAssist = callable<
  [string, string, string, string, boolean?, boolean?],
  { ok?: boolean; needs_screen_retry?: boolean; transcript?: string; tipData?: TipData; error?: string; can_retry_last?: boolean }
>("complete_voice_assist");
export const retryLastVoiceAssist = callable<
  [string, string, boolean?, boolean?],
  { ok?: boolean; needs_screen_retry?: boolean; transcript?: string; tipData?: TipData; error?: string; can_retry_last?: boolean }
>("retry_last_voice_assist");
export const getVoiceState = callable<[], VoiceStatePayload>("get_voice_state");
export const transcribeLivePreview = callable<[string, string], { ok?: boolean; transcript?: string }>(
  "transcribe_live_preview"
);
export const prewarmLiveWs = callable<
  [],
  { ok?: boolean; warm?: boolean; warming?: boolean; busy?: boolean }
>("prewarm_live_ws");
export const startWebLiveStream = callable<[], { ok?: boolean }>("start_web_live_stream");
export const pushWebLivePcm = callable<
  [string],
  { ok?: boolean; live_transcript?: string; ws_connected?: boolean }
>("push_web_live_pcm");
