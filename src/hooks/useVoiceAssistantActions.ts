import type { MutableRefObject } from "react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  completeVoiceAssist,
  getVoiceState,
  prepareWebVoiceAssist,
  prewarmLiveWs,
  resetNativeVoiceCapture,
  retryLastVoiceAssist,
  startNativeVoiceCapture,
  stopAndTranscribeNative,
} from "../api";
import { useScreenPeek } from "./useScreenPeek";
import { useWebAudioCapture } from "./useWebAudioCapture";
import { qamStore } from "../state/qamStore";
import {
  type ActiveGameInfo,
  PROVIDER_SPECS,
  type PluginSettingsData,
  type RecordingMode,
  type TipData,
  type VoiceState,
} from "../types";

interface UseVoiceAssistantActionsOptions {
  mountedRef: MutableRefObject<boolean>;
  isQuickAccessVisible: boolean;
  settingsRef: MutableRefObject<PluginSettingsData | null>;
  activeGameRef: MutableRefObject<ActiveGameInfo>;
  hasApiKey: boolean;
  refreshActiveGame: () => Promise<ActiveGameInfo>;
  scrollResponseIntoView: () => void;
  scheduleFocusRestore: (overrideFocusId?: string) => void;
}

export function useVoiceAssistantActions({
  mountedRef,
  isQuickAccessVisible,
  settingsRef,
  activeGameRef,
  hasApiKey,
  refreshActiveGame,
  scrollResponseIntoView,
  scheduleFocusRestore,
}: UseVoiceAssistantActionsOptions) {
  const [voiceState, setVoiceState] = useState<VoiceState>(qamStore.voiceState);
  const [voiceBackend, setVoiceBackend] = useState<string>("");
  const [liveTranscript, setLiveTranscript] = useState<string>("");
  const [pendingTranscript, setPendingTranscript] = useState<string>("");
  const [thinkingStatus, setThinkingStatus] = useState<string>("");
  const [micLevel, setMicLevel] = useState<number>(0);
  const [speechDetected, setSpeechDetected] = useState<boolean>(false);
  const [responseTip, setResponseTip] = useState<TipData | null>(qamStore.responseTip);
  const [responseError, setResponseError] = useState<string | null>(qamStore.responseError);
  const [canRetryLastVoice, setCanRetryLastVoice] = useState<boolean>(qamStore.canRetryLastVoice);
  const [resettingVoice, setResettingVoice] = useState<boolean>(false);

  const recordingModeRef = useRef<RecordingMode>(qamStore.recordingMode);
  const lastVoiceSeqRef = useRef<number>(qamStore.lastVoiceSeq);
  const initialVoiceHydratedRef = useRef<boolean>(qamStore.lastVoiceSeq > 0);
  const liveTranscriptRef = useRef<string>("");
  const voicePollInflightRef = useRef<boolean>(false);
  const voiceActionEpochRef = useRef<number>(0);
  const resettingVoiceRef = useRef<boolean>(false);
  const retryingLastVoiceRef = useRef<boolean>(false);

  const applyTipSuccess = useCallback((tipData: TipData, transcript?: string) => {
    const nextTip: TipData = { ...tipData, transcript: transcript || undefined };
    qamStore.canRetryLastVoice = false;
    qamStore.pendingRetryTranscript = "";
    setCanRetryLastVoice(false);
    qamStore.responseTip = nextTip;
    qamStore.responseError = null;
    setResponseTip(nextTip);
    setResponseError(null);
  }, []);

  const applyVoiceError = useCallback((message: string, retryable: boolean) => {
    qamStore.canRetryLastVoice = retryable;
    setCanRetryLastVoice(retryable);
    qamStore.responseError = message;
    setResponseError(message);
  }, []);

  const { startWebCapture, resetWebCapture, stopAndPackWebAudio, disposeWebCapture } = useWebAudioCapture({
    mountedRef,
    recordingModeRef,
    settingsRef,
    liveTranscriptRef,
    onLiveTranscript: setLiveTranscript,
    onMicLevel: setMicLevel,
    onSpeechDetected: setSpeechDetected,
  });

  const syncVoiceState = useCallback(() => {
    if (voicePollInflightRef.current) return;
    const reqEpoch = voiceActionEpochRef.current;
    voicePollInflightRef.current = true;

    getVoiceState()
      .then((vs) => {
        if (!mountedRef.current || reqEpoch !== voiceActionEpochRef.current) return;
        const seq = Number(vs.seq || 0);
        if (vs.backend) setVoiceBackend(vs.backend);

        if (vs.state === "recording") {
          if (recordingModeRef.current === "none") recordingModeRef.current = "native";
          qamStore.recordingMode = "native";
          qamStore.voiceState = "recording";
          setVoiceState("recording");

          if (typeof vs.mic_level === "number") setMicLevel(vs.mic_level);
          if (typeof vs.speech_detected === "boolean") setSpeechDetected(vs.speech_detected);
          if (typeof vs.live_transcript === "string") {
            const cleaned = vs.live_transcript.trim();
            if (cleaned !== liveTranscriptRef.current) {
              liveTranscriptRef.current = cleaned;
              setLiveTranscript(cleaned);
            }
          }
        } else if (vs.state === "thinking") {
          if (recordingModeRef.current === "native") recordingModeRef.current = "none";
          qamStore.recordingMode = "none";
          qamStore.voiceState = "thinking";
          setVoiceState("thinking");

          if (typeof vs.thinking_status === "string" && vs.thinking_status) {
            setThinkingStatus(vs.thinking_status);
          }
        } else {
          if (recordingModeRef.current === "native") recordingModeRef.current = "none";
          if (recordingModeRef.current === "none") {
            qamStore.recordingMode = "none";
            qamStore.voiceState = "idle";
            setVoiceState("idle");
          }
        }

        if (typeof vs.can_retry_last === "boolean" && recordingModeRef.current === "none" && qamStore.voiceState === "idle") {
          qamStore.canRetryLastVoice = vs.can_retry_last;
          setCanRetryLastVoice(vs.can_retry_last);
        }

        if (seq > lastVoiceSeqRef.current) {
          const shouldAutoScroll = initialVoiceHydratedRef.current;
          lastVoiceSeqRef.current = seq;
          qamStore.lastVoiceSeq = seq;
          initialVoiceHydratedRef.current = true;

          if (vs.tipData && !vs.error) {
            applyTipSuccess(vs.tipData, vs.transcript);
            setPendingTranscript("");
            if (shouldAutoScroll) scrollResponseIntoView();
          } else if (vs.error) {
            applyVoiceError(vs.error, Boolean(vs.can_retry_last));
            setPendingTranscript("");
            if (shouldAutoScroll) scrollResponseIntoView();
          }
        } else {
          initialVoiceHydratedRef.current = true;
        }
      })
      .catch(() => {})
      .finally(() => {
        voicePollInflightRef.current = false;
      });
  }, [mountedRef, scrollResponseIntoView, applyTipSuccess, applyVoiceError]);

  useEffect(() => {
    if (isQuickAccessVisible && hasApiKey && voiceState === "idle") {
      void prewarmLiveWs().catch(() => {});
    }
  }, [isQuickAccessVisible, hasApiKey, voiceState]);

  useEffect(() => {
    const shouldPoll =
      isQuickAccessVisible ||
      voiceState !== "idle" ||
      recordingModeRef.current !== "none" ||
      qamStore.voiceState !== "idle";
    if (!shouldPoll) return;
    const intervalMs = voiceState === "recording" ? 50 : voiceState === "thinking" ? 350 : 900;
    const pollId = window.setInterval(() => {
      if (recordingModeRef.current !== "web") {
        syncVoiceState();
      }
    }, intervalMs);
    return () => window.clearInterval(pollId);
  }, [isQuickAccessVisible, voiceState, syncVoiceState]);

  const captureUnobstructedScreenViaPeek = useScreenPeek({
    mountedRef,
    isQuickAccessVisible,
    settingsRef,
    scheduleFocusRestore,
  });

  const stopAndSendVoice = useCallback(async () => {
    const mode = recordingModeRef.current;
    if (mode === "none" && voiceState !== "recording" && qamStore.recordingMode === "none") return;
    voiceActionEpochRef.current += 1;
    const capturedPreview = liveTranscriptRef.current.trim();
    setPendingTranscript(capturedPreview);
    setThinkingStatus("Transcribing audio...");
    liveTranscriptRef.current = "";
    setLiveTranscript("");
    setMicLevel(0);
    setSpeechDetected(false);

    recordingModeRef.current = "none";
    qamStore.recordingMode = "none";
    qamStore.voiceState = "thinking";
    setVoiceState("thinking");
    qamStore.responseError = null;
    setResponseError(null);
    scrollResponseIntoView();

    const currentSens = Number(settingsRef.current?.mic_sensitivity ?? 75);
    const visionEnabled = Boolean(settingsRef.current?.screen_vision_enabled ?? true);
    const searchEnabled = Boolean(settingsRef.current?.search_grounding_enabled ?? true);
    const cachedIsGame = Boolean(activeGameRef.current?.is_game);

    const gamePromise = refreshActiveGame();
    let stage1Promise: Promise<{
      ok?: boolean;
      transcript?: string;
      needs_vision?: boolean;
      needs_web_search?: boolean;
      needs_audio_fallback?: boolean;
      error?: string;
      can_retry_last?: boolean;
    }>;

    if (mode === "web") {
      const { base64, maxWindowLevel, peakLevel } = stopAndPackWebAudio(currentSens);
      if (!capturedPreview && maxWindowLevel < 2 && peakLevel < 3) {
        qamStore.voiceState = "idle";
        setVoiceState("idle");
        setPendingTranscript("");
        setThinkingStatus("");
        qamStore.canRetryLastVoice = false;
        qamStore.pendingRetryTranscript = "";
        setCanRetryLastVoice(false);
        const errText = `No microphone audio detected (${Math.max(maxWindowLevel, peakLevel)}% peak). Check SteamOS mic input or raise Mic Sensitivity.`;
        qamStore.responseError = errText;
        setResponseError(errText);
        scrollResponseIntoView();
        return;
      }
      stage1Promise = prepareWebVoiceAssist(base64, "audio/wav", capturedPreview, cachedIsGame);
    } else {
      stage1Promise = stopAndTranscribeNative(cachedIsGame);
    }

    const [resolvedGame, stage1] = await Promise.all([gamePromise, stage1Promise]);
    const activeGameTitle = resolvedGame.is_game ? resolvedGame.title : "";
    const gameContextJson = JSON.stringify(resolvedGame);

    if (!stage1?.ok || stage1.error) {
      qamStore.voiceState = "idle";
      setVoiceState("idle");
      setPendingTranscript("");
      setThinkingStatus("");
      const stage1Retryable = Boolean(stage1?.can_retry_last);
      qamStore.canRetryLastVoice = stage1Retryable;
      setCanRetryLastVoice(stage1Retryable);
      const errMsg = stage1?.error || "Voice capture failed.";
      qamStore.responseError = errMsg;
      setResponseError(errMsg);
      scrollResponseIntoView();
      return;
    }

    let resolvedTranscript = (stage1.transcript || capturedPreview || "").trim();
    if (resolvedTranscript) {
      qamStore.pendingRetryTranscript = resolvedTranscript;
      setPendingTranscript(resolvedTranscript);
    }

    let didCaptureCleanVision = false;
    if (visionEnabled && stage1.needs_vision) {
      setThinkingStatus("Peeking past menu to capture screen...");
      await new Promise<void>((r) => window.setTimeout(r, 150));
      await captureUnobstructedScreenViaPeek();
      didCaptureCleanVision = true;
      setThinkingStatus("Analyzing screen & question...");
    } else if (searchEnabled && stage1.needs_web_search) {
      setThinkingStatus("Searching the web for up-to-date info...");
    } else {
      const pid = settingsRef.current?.active_answer_provider || "gemini";
      const hasProviderKey = pid === "gemini" ? true : Boolean(settingsRef.current?.provider_status?.[pid]?.has_key);
      const effectivePid = hasProviderKey ? pid : "gemini";
      const label = PROVIDER_SPECS[effectivePid]?.shortLabel || "Gemini";
      setThinkingStatus(`Fetching ${label} response...`);
    }

    let finalRes = await completeVoiceAssist(
      resolvedTranscript,
      activeGameTitle,
      "",
      gameContextJson,
      didCaptureCleanVision,
      visionEnabled && !didCaptureCleanVision
    );

    if (finalRes?.needs_screen_retry && visionEnabled) {
      if (finalRes.transcript) {
        resolvedTranscript = finalRes.transcript;
        qamStore.pendingRetryTranscript = resolvedTranscript;
        setPendingTranscript(resolvedTranscript);
      }
      setThinkingStatus("Screen context needed — peeking cleanly...");
      await new Promise<void>((r) => window.setTimeout(r, 150));
      await captureUnobstructedScreenViaPeek();
      setThinkingStatus("Analyzing screen & question...");
      finalRes = await completeVoiceAssist(resolvedTranscript, activeGameTitle, "", gameContextJson, true, false);
    }

    qamStore.voiceState = "idle";
    setVoiceState("idle");
    setPendingTranscript("");
    setThinkingStatus("");
    if (finalRes?.ok && finalRes.tipData) {
      applyTipSuccess(finalRes.tipData, finalRes.transcript || resolvedTranscript);
    } else {
      applyVoiceError(
        finalRes?.error || "Voice capture failed.",
        Boolean(finalRes?.can_retry_last ?? resolvedTranscript)
      );
    }
    if (settingsRef.current?.has_api_key) {
      void prewarmLiveWs().catch(() => {});
    }
    scrollResponseIntoView();
  }, [
    voiceState,
    settingsRef,
    activeGameRef,
    stopAndPackWebAudio,
    refreshActiveGame,
    scrollResponseIntoView,
    captureUnobstructedScreenViaPeek,
    applyTipSuccess,
    applyVoiceError,
  ]);

  const handleVoiceToggle = useCallback(async () => {
    if (voiceState === "thinking" || qamStore.voiceState === "thinking") return;
    if (voiceState === "recording" || recordingModeRef.current !== "none" || qamStore.recordingMode !== "none") {
      await stopAndSendVoice();
      return;
    }

    voiceActionEpochRef.current += 1;
    qamStore.responseError = null;
    qamStore.canRetryLastVoice = false;
    qamStore.pendingRetryTranscript = "";
    setResponseError(null);
    setCanRetryLastVoice(false);
    setPendingTranscript("");
    setThinkingStatus("");
    liveTranscriptRef.current = "";
    setLiveTranscript("");
    setMicLevel(0);
    setSpeechDetected(false);
    scrollResponseIntoView();

    try {
      const nativeRes = await startNativeVoiceCapture(true);
      if (nativeRes.ok) {
        voiceActionEpochRef.current += 1;
        recordingModeRef.current = "native";
        qamStore.recordingMode = "native";
        qamStore.voiceState = "recording";
        if (nativeRes.backend) setVoiceBackend(nativeRes.backend);
        setVoiceState("recording");
        scrollResponseIntoView();
        return;
      }
      if (!nativeRes.fallback_web) {
        const errMsg = nativeRes.error || "Unable to start Steam Deck microphone.";
        qamStore.responseError = errMsg;
        setResponseError(errMsg);
        scrollResponseIntoView();
        return;
      }
    } catch (err) {
      console.warn("[DeckAssist] native voice start failed, falling back to Web Audio:", err);
    }

    try {
      recordingModeRef.current = "web";
      const started = await startWebCapture();
      if (!started) {
        recordingModeRef.current = "none";
        return;
      }
      qamStore.recordingMode = "web";
      qamStore.voiceState = "recording";
      setVoiceBackend("webaudio");
      setVoiceState("recording");
      scrollResponseIntoView();
    } catch {
      recordingModeRef.current = "none";
      const errMsg = "Microphone unavailable in Gaming Mode. Check SteamOS mic input in Audio settings.";
      qamStore.responseError = errMsg;
      setResponseError(errMsg);
      scrollResponseIntoView();
    }
  }, [voiceState, stopAndSendVoice, scrollResponseIntoView, startWebCapture]);

  const handleResetVoice = useCallback(async () => {
    if (
      resettingVoiceRef.current ||
      (voiceState !== "recording" && recordingModeRef.current === "none" && qamStore.recordingMode === "none")
    ) {
      return;
    }
    resettingVoiceRef.current = true;
    setResettingVoice(true);
    voiceActionEpochRef.current += 1;
    qamStore.responseError = null;
    qamStore.canRetryLastVoice = false;
    qamStore.pendingRetryTranscript = "";
    setResponseError(null);
    setCanRetryLastVoice(false);
    liveTranscriptRef.current = "";
    setLiveTranscript("");
    setMicLevel(0);
    setSpeechDetected(false);

    try {
      if (recordingModeRef.current === "web") {
        resetWebCapture();
        scrollResponseIntoView();
        return;
      }

      const res = await resetNativeVoiceCapture();
      if (!mountedRef.current) return;
      if (!res.ok) {
        const errMsg = res.error || "Unable to reset microphone capture.";
        qamStore.responseError = errMsg;
        setResponseError(errMsg);
        qamStore.recordingMode = "none";
        qamStore.voiceState = "idle";
        recordingModeRef.current = "none";
        setVoiceState("idle");
      } else {
        recordingModeRef.current = "native";
        qamStore.recordingMode = "native";
        qamStore.voiceState = "recording";
        if (res.backend) setVoiceBackend(res.backend);
        setVoiceState("recording");
        scheduleFocusRestore("voice-reset");
      }
    } catch {
      if (mountedRef.current) {
        const errMsg = "Unable to reset voice capture.";
        qamStore.responseError = errMsg;
        setResponseError(errMsg);
      }
    } finally {
      resettingVoiceRef.current = false;
      if (mountedRef.current) {
        setResettingVoice(false);
        scrollResponseIntoView();
      }
    }
  }, [voiceState, mountedRef, resetWebCapture, scrollResponseIntoView, scheduleFocusRestore]);

  const handleRetryLastVoice = useCallback(async () => {
    if (
      retryingLastVoiceRef.current ||
      voiceState !== "idle" ||
      qamStore.voiceState !== "idle" ||
      !settingsRef.current?.has_api_key
    ) {
      return;
    }
    retryingLastVoiceRef.current = true;
    voiceActionEpochRef.current += 1;
    const visionEnabled = Boolean(settingsRef.current?.screen_vision_enabled ?? true);
    qamStore.voiceState = "thinking";
    setVoiceState("thinking");
    qamStore.responseError = null;
    setResponseError(null);
    setPendingTranscript(qamStore.pendingRetryTranscript);
    setThinkingStatus("Retrying your last question...");
    scrollResponseIntoView();

    try {
      const resolvedGame = await refreshActiveGame();
      const activeGameTitle = resolvedGame.is_game ? resolvedGame.title : "";
      const gameContextJson = JSON.stringify(resolvedGame);

      let finalRes = await retryLastVoiceAssist(activeGameTitle, gameContextJson, false, visionEnabled);

      if (finalRes?.needs_screen_retry && visionEnabled) {
        if (finalRes.transcript) {
          qamStore.pendingRetryTranscript = finalRes.transcript;
          setPendingTranscript(finalRes.transcript);
        }
        setThinkingStatus("Screen context needed — peeking cleanly...");
        await new Promise<void>((r) => window.setTimeout(r, 150));
        await captureUnobstructedScreenViaPeek();
        setThinkingStatus("Analyzing screen & question...");
        finalRes = await retryLastVoiceAssist(activeGameTitle, gameContextJson, true, false);
      }

      if (!mountedRef.current) return;
      if (finalRes?.ok && finalRes.tipData) {
        applyTipSuccess(finalRes.tipData, finalRes.transcript || qamStore.pendingRetryTranscript);
        scheduleFocusRestore("voice-btn");
      } else {
        const retryable = Boolean(finalRes?.can_retry_last);
        applyVoiceError(finalRes?.error || "Retry failed. Try asking again.", retryable);
        if (retryable) {
          scheduleFocusRestore("voice-retry-last");
        }
      }
    } catch {
      if (mountedRef.current) {
        const errMsg = "Unable to retry last voice question.";
        qamStore.responseError = errMsg;
        setResponseError(errMsg);
      }
    } finally {
      retryingLastVoiceRef.current = false;
      qamStore.voiceState = "idle";
      if (mountedRef.current) {
        setVoiceState("idle");
        setPendingTranscript("");
        setThinkingStatus("");
        scrollResponseIntoView();
      }
      if (settingsRef.current?.has_api_key) {
        void prewarmLiveWs().catch(() => {});
      }
    }
  }, [
    voiceState,
    mountedRef,
    settingsRef,
    refreshActiveGame,
    scrollResponseIntoView,
    captureUnobstructedScreenViaPeek,
    scheduleFocusRestore,
    applyTipSuccess,
    applyVoiceError,
  ]);

  return {
    voiceState,
    voiceBackend,
    liveTranscript,
    pendingTranscript,
    thinkingStatus,
    micLevel,
    speechDetected,
    responseTip,
    responseError,
    canRetryLastVoice,
    resettingVoice,
    syncVoiceState,
    handleVoiceToggle,
    handleResetVoice,
    handleRetryLastVoice,
    disposeVoiceActions: disposeWebCapture,
  };
}
