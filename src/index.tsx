import React, { useCallback, useEffect, useRef, useState } from "react";
import { definePlugin, useQuickAccessVisible } from "@decky/api";
import {
  ButtonItem,
  DialogButton,
  DropdownItem,
  Focusable,
  Navigation,
  PanelSection,
  PanelSectionRow,
  QuickAccessTab,
  SliderField,
  TextField,
  ToggleField,
  showModal,
} from "@decky/ui";
import {
  captureCleanScreenSnapshot,
  clearApiKey,
  completeVoiceAssist,
  detectActiveGame,
  getSettings,
  getVoiceState,
  getWifiReceiverStatus,
  prepareWebVoiceAssist,
  prewarmLiveWs,
  pushWebLivePcm,
  resetNativeVoiceCapture,
  retryLastVoiceAssist,
  saveAndVerifyApiKey,
  saveSettings,
  startNativeVoiceCapture,
  startWebLiveStream,
  startWifiKeyReceiver,
  stopAndTranscribeNative,
  stopWifiKeyReceiver,
  transcribeLivePreview,
} from "./api";
import { GeminiStarSvg, QrCodeSvg } from "./components/Icons";
import { PreferencesGuideModal } from "./components/PreferencesGuideModal";
import {
  ActiveGameInfo,
  SPOILER_OPTION_INFO,
  STYLE_OPTION_INFO,
  TipData,
  WifiInfo,
} from "./types";
import { calcGateThreshold, encodePcm16Base64, encodeWav16kBase64 } from "./utils/audio";
import {
  focusElementInside,
  getScrollParent,
  smartScrollQamTarget,
  stepResponseReadingScroll,
} from "./utils/qamScroll";
import { collectSteamClientContext } from "./utils/steamClient";

const FlexPanelSection = PanelSection as React.ComponentType<any>;

let globalRecordingMode: "none" | "native" | "web" = "none";
let globalVoiceState: "idle" | "recording" | "thinking" = "idle";
let globalCachedSettings: Record<string, any> | null = null;
let globalResponseTip: TipData | null = null;
let globalResponseError: string | null = null;
let globalCanRetryLastVoice = false;
let globalPendingRetryTranscript = "";
let globalLastVoiceSeq = 0;
let globalLastFocusedId: string | null = null;
let globalLastScrollTop = 0;
let globalSettingsDirty = false;
let globalActiveGame: ActiveGameInfo = { title: "SteamOS Home", appid: 0, is_game: false };

function QuickAccessSettings() {
  const [settings, setSettings] = useState<Record<string, any> | null>(globalCachedSettings);
  const [activeGame, setActiveGame] = useState<ActiveGameInfo>(globalActiveGame);
  const [editingKey, setEditingKey] = useState(false);
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [keyBusy, setKeyBusy] = useState(false);
  const [keyMessage, setKeyMessage] = useState<string | null>(null);
  const [wifiInfo, setWifiInfo] = useState<WifiInfo | null>(null);

  const [voiceState, setVoiceState] = useState<"idle" | "recording" | "thinking">(globalVoiceState);
  const [voiceBackend, setVoiceBackend] = useState<string>("");
  const [liveTranscript, setLiveTranscript] = useState<string>("");
  const [pendingTranscript, setPendingTranscript] = useState<string>("");
  const [thinkingStatus, setThinkingStatus] = useState<string>("");
  const [micLevel, setMicLevel] = useState<number>(0);
  const [speechDetected, setSpeechDetected] = useState<boolean>(false);
  const [responseTip, setResponseTip] = useState<TipData | null>(globalResponseTip);
  const [responseError, setResponseError] = useState<string | null>(globalResponseError);
  const [canRetryLastVoice, setCanRetryLastVoice] = useState<boolean>(globalCanRetryLastVoice);
  const [resettingVoice, setResettingVoice] = useState<boolean>(false);
  const [responseFocused, setResponseFocused] = useState<boolean>(false);

  const settingsRef = useRef<Record<string, any> | null>(globalCachedSettings);
  const activeGameRef = useRef<ActiveGameInfo>(globalActiveGame);
  const pendingSaveTimerRef = useRef<number | null>(null);
  const saveInFlightRef = useRef<boolean>(false);
  const pendingResaveRef = useRef<boolean>(false);

  const recordingModeRef = useRef<"none" | "native" | "web">(globalRecordingMode);
  const lastVoiceSeqRef = useRef<number>(globalLastVoiceSeq);
  const initialVoiceHydratedRef = useRef<boolean>(globalLastVoiceSeq > 0);
  const liveTranscriptRef = useRef<string>("");
  const rootRef = useRef<HTMLDivElement | null>(null);
  const responseBoxRef = useRef<HTMLDivElement | null>(null);
  const wifiCardRef = useRef<HTMLDivElement | null>(null);
  const steamContextRef = useRef<HTMLDivElement | null>(null);
  const wasVisibleRef = useRef<boolean>(false);

  const audioCtxRef = useRef<AudioContext | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const procRef = useRef<ScriptProcessorNode | null>(null);
  const gainRef = useRef<GainNode | null>(null);
  const chunksRef = useRef<Float32Array[]>([]);
  const chunkSamplesRef = useRef<number>(0);
  const webPreviewTimerRef = useRef<number | null>(null);
  const webPreviewBusyRef = useRef<boolean>(false);
  const webPreviewLastChunksRef = useRef<number>(0);
  const webSpeechRecRef = useRef<{ stop: () => void } | null>(null);
  const webPendingLiveChunksRef = useRef<Float32Array[]>([]);
  const webPendingLiveSamplesRef = useRef<number>(0);
  const webLiveChainRef = useRef<Promise<void>>(Promise.resolve());
  const webLiveStreamActiveRef = useRef<boolean>(false);
  const webWsConnectedRef = useRef<boolean>(false);
  const scrollTimerRef = useRef<number | null>(null);
  const focusTimersRef = useRef<number[]>([]);
  const smartScrollTimersRef = useRef<number[]>([]);
  const restoringFocusRef = useRef<boolean>(false);
  const lastAutoScrolledIdRef = useRef<string | null>(null);
  const lastFocusIdRef = useRef<string | null>(globalLastFocusedId);
  const visionPeekRef = useRef<boolean>(false);
  const voicePollInflightRef = useRef<boolean>(false);
  const voiceActionEpochRef = useRef<number>(0);
  const webLiveEpochRef = useRef<number>(0);
  const resettingVoiceRef = useRef<boolean>(false);
  const retryingLastVoiceRef = useRef<boolean>(false);
  const mountedRef = useRef<boolean>(true);

  const isQuickAccessVisible = typeof useQuickAccessVisible === "function" ? useQuickAccessVisible() : true;

  const cleanupWebAudio = useCallback(() => {
    if (procRef.current) {
      procRef.current.onaudioprocess = null;
      try {
        procRef.current.disconnect();
      } catch {}
      procRef.current = null;
    }
    if (gainRef.current) {
      try {
        gainRef.current.disconnect();
      } catch {}
      gainRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    if (audioCtxRef.current) {
      audioCtxRef.current.close().catch(() => {});
      audioCtxRef.current = null;
    }
    chunksRef.current = [];
    chunkSamplesRef.current = 0;
  }, []);

  const scrollResponseIntoView = useCallback(() => {
    if (scrollTimerRef.current !== null) {
      window.clearTimeout(scrollTimerRef.current);
    }
    scrollTimerRef.current = window.setTimeout(() => {
      scrollTimerRef.current = null;
      const box = responseBoxRef.current;
      const scroller = getScrollParent(rootRef.current);
      if (box && scroller) {
        const usable = Math.max(140, scroller.clientHeight - 68);
        if (box.getBoundingClientRect().height > usable * 0.62) {
          smartScrollQamTarget(rootRef.current, "response-card", null, false, "voice-btn");
          return;
        }
      }
      smartScrollQamTarget(rootRef.current, "voice-btn", responseBoxRef.current, false, null);
    }, 60);
  }, []);

  const flushSettingsSave = useCallback(() => {
    if (pendingSaveTimerRef.current !== null) {
      window.clearTimeout(pendingSaveTimerRef.current);
      pendingSaveTimerRef.current = null;
    }
    const payload = settingsRef.current;
    if (!payload) return;
    if (saveInFlightRef.current) {
      pendingResaveRef.current = true;
      return;
    }
    saveInFlightRef.current = true;
    globalSettingsDirty = false;
    saveSettings(payload)
      .catch(() => {})
      .finally(() => {
        saveInFlightRef.current = false;
        if (pendingResaveRef.current) {
          pendingResaveRef.current = false;
          flushSettingsSave();
        }
      });
  }, []);

  const getCompanionForFocus = useCallback((focusId: string | null): HTMLElement | null => {
    if (focusId === "voice-btn" || focusId === "voice-reset" || focusId === "voice-retry-last") {
      return responseBoxRef.current;
    }
    if (focusId === "key-wifi") return wifiCardRef.current;
    if (focusId === "screen-vision") return steamContextRef.current;
    return null;
  }, []);

  const triggerSmartScroll = useCallback(
    (focusId: string | null, force: boolean = false, prevFocusId: string | null = null) => {
      if (!focusId || restoringFocusRef.current) return;
      if (!force && lastAutoScrolledIdRef.current === focusId) return;
      lastAutoScrolledIdRef.current = focusId;
      for (const tid of smartScrollTimersRef.current) {
        window.clearTimeout(tid);
      }
      smartScrollTimersRef.current = [];
      const companion = getCompanionForFocus(focusId);
      window.requestAnimationFrame(() => {
        if (!mountedRef.current || restoringFocusRef.current) return;
        smartScrollQamTarget(rootRef.current, focusId, companion, false, prevFocusId);
      });
      smartScrollTimersRef.current.push(
        window.setTimeout(() => {
          if (!mountedRef.current || restoringFocusRef.current) return;
          smartScrollQamTarget(rootRef.current, focusId, getCompanionForFocus(focusId), false, prevFocusId);
        }, 55)
      );
    },
    [getCompanionForFocus]
  );

  const scheduleFocusRestore = useCallback((overrideFocusId?: string) => {
    const focusId = overrideFocusId || globalLastFocusedId || settingsRef.current?.last_focused_id || null;
    const savedScroll = globalLastScrollTop;
    for (const tid of focusTimersRef.current) {
      window.clearTimeout(tid);
    }
    focusTimersRef.current = [];
    if (!settingsRef.current) {
      restoringFocusRef.current = false;
      return;
    }
    restoringFocusRef.current = true;
    const runRestore = () => {
      if (!mountedRef.current) return;
      const root = rootRef.current;
      if (!root) return;
      const scroller = getScrollParent(root);
      if (scroller && !overrideFocusId && savedScroll > 0) {
        scroller.scrollTop = savedScroll;
      }
      if (focusId) {
        lastAutoScrolledIdRef.current = focusId;
        lastFocusIdRef.current = focusId;
        focusElementInside(root, focusId);
      }
    };
    window.requestAnimationFrame(runRestore);
    focusTimersRef.current.push(
      window.setTimeout(runRestore, 60),
      window.setTimeout(() => {
        runRestore();
        restoringFocusRef.current = false;
      }, 155)
    );
  }, []);

  const recordFocusTarget = useCallback((focusId: string | null) => {
    if (!focusId) return;
    lastFocusIdRef.current = focusId;
    globalLastFocusedId = focusId;
    const scroller = getScrollParent(rootRef.current);
    if (scroller && scroller.scrollTop > 0) {
      globalLastScrollTop = scroller.scrollTop;
    }
    if (settingsRef.current && settingsRef.current.last_focused_id !== focusId) {
      const next = { ...settingsRef.current, last_focused_id: focusId };
      settingsRef.current = next;
      globalCachedSettings = next;
    }
  }, []);

  const loadSettings = useCallback(() => {
    getSettings()
      .then((s) => {
        if (!s || typeof s !== "object") return;
        if (globalSettingsDirty && settingsRef.current) {
          const merged = {
            ...s,
            ...settingsRef.current,
            has_api_key: s.has_api_key,
            key_masked: s.key_masked,
            account_profile: {
              ...(s.account_profile || {}),
              ...(settingsRef.current.account_profile || {}),
            },
          };
          settingsRef.current = merged;
          globalCachedSettings = merged;
          setSettings(merged);
          return;
        }
        settingsRef.current = s;
        globalCachedSettings = s;
        if (!globalLastFocusedId && typeof s.last_focused_id === "string" && s.last_focused_id) {
          globalLastFocusedId = s.last_focused_id;
        }
        setSettings(s);
      })
      .catch(() => {});
  }, []);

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
          if (recordingModeRef.current === "none") {
            recordingModeRef.current = "native";
          }
          globalRecordingMode = "native";
          globalVoiceState = "recording";
          setVoiceState("recording");
          if (typeof vs.mic_level === "number") {
            setMicLevel(vs.mic_level);
          }
          if (typeof vs.speech_detected === "boolean") {
            setSpeechDetected(vs.speech_detected);
          }
          if (typeof vs.live_transcript === "string") {
            const cleaned = vs.live_transcript.trim();
            if (cleaned !== liveTranscriptRef.current) {
              liveTranscriptRef.current = cleaned;
              setLiveTranscript(cleaned);
            }
          }
        } else if (vs.state === "thinking") {
          if (recordingModeRef.current === "native") {
            recordingModeRef.current = "none";
          }
          globalRecordingMode = "none";
          globalVoiceState = "thinking";
          setVoiceState("thinking");
        } else {
          if (recordingModeRef.current === "native") {
            recordingModeRef.current = "none";
          }
          if (recordingModeRef.current === "none") {
            globalRecordingMode = "none";
            globalVoiceState = "idle";
            setVoiceState("idle");
          }
        }
        if (typeof vs.can_retry_last === "boolean" && recordingModeRef.current === "none" && globalVoiceState === "idle") {
          globalCanRetryLastVoice = vs.can_retry_last;
          setCanRetryLastVoice(vs.can_retry_last);
        }
        if (seq > lastVoiceSeqRef.current) {
          const shouldAutoScroll = initialVoiceHydratedRef.current;
          lastVoiceSeqRef.current = seq;
          globalLastVoiceSeq = seq;
          initialVoiceHydratedRef.current = true;
          if (vs.tipData && !vs.error) {
            const nextTip = { ...vs.tipData, transcript: vs.transcript || undefined };
            globalCanRetryLastVoice = false;
            globalPendingRetryTranscript = "";
            setCanRetryLastVoice(false);
            globalResponseTip = nextTip;
            globalResponseError = null;
            setResponseTip(nextTip);
            setResponseError(null);
            setPendingTranscript("");
            if (shouldAutoScroll) scrollResponseIntoView();
          } else if (vs.error) {
            const retryable = Boolean(vs.can_retry_last);
            globalCanRetryLastVoice = retryable;
            setCanRetryLastVoice(retryable);
            globalResponseError = vs.error;
            setResponseError(vs.error);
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
  }, [scrollResponseIntoView]);

  const refreshActiveGame = useCallback(async (): Promise<ActiveGameInfo> => {
    const fe = collectSteamClientContext();
    try {
      const res = await detectActiveGame(fe.title || "", Number(fe.appid || 0), JSON.stringify(fe));
      if (res && typeof res.title === "string") {
        const info: ActiveGameInfo = {
          ...res,
          title: res.title || fe.title || "SteamOS Home",
          appid: Number(res.appid || fe.appid || 0),
          is_game: Boolean(res.is_game || fe.title),
        };
        globalActiveGame = info;
        activeGameRef.current = info;
        setActiveGame(info);
        return info;
      }
    } catch {}
    if (fe.title) {
      const info: ActiveGameInfo = { ...fe, title: fe.title, appid: Number(fe.appid || 0), is_game: true };
      globalActiveGame = info;
      activeGameRef.current = info;
      setActiveGame(info);
      return info;
    }
    return activeGameRef.current;
  }, []);

  useEffect(() => {
    const justShown = isQuickAccessVisible && !wasVisibleRef.current;
    wasVisibleRef.current = isQuickAccessVisible;
    if (justShown) {
      void refreshActiveGame();
      scheduleFocusRestore();
    }
  }, [isQuickAccessVisible, refreshActiveGame, scheduleFocusRestore]);

  useEffect(() => {
    if (isQuickAccessVisible && settings?.has_api_key && voiceState === "idle") {
      void prewarmLiveWs().catch(() => {});
    }
  }, [isQuickAccessVisible, settings?.has_api_key, voiceState]);

  useEffect(() => {
    if (wifiInfo?.active) {
      const tid = window.setTimeout(() => {
        smartScrollQamTarget(rootRef.current, "key-wifi", wifiCardRef.current, false);
      }, 60);
      return () => window.clearTimeout(tid);
    }
  }, [wifiInfo?.active]);

  useEffect(() => {
    if (!isQuickAccessVisible) return;
    const id = window.setInterval(() => {
      void refreshActiveGame();
    }, 8000);
    return () => window.clearInterval(id);
  }, [isQuickAccessVisible, refreshActiveGame]);

  useEffect(() => {
    if (!isQuickAccessVisible) return;
    const scroller = getScrollParent(rootRef.current);
    if (!scroller) return;
    const onScroll = () => {
      if (isQuickAccessVisible) {
        globalLastScrollTop = scroller.scrollTop;
      }
    };
    scroller.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      scroller.removeEventListener("scroll", onScroll);
    };
  }, [isQuickAccessVisible, settings !== null]);

  useEffect(() => {
    mountedRef.current = true;
    loadSettings();
    syncVoiceState();
    void refreshActiveGame();
    scheduleFocusRestore();
    getWifiReceiverStatus()
      .then((st) => {
        if (mountedRef.current && st.active) {
          setWifiInfo({ active: true, url: st.url, pin: st.pin, qr_rows: st.qr_rows || [] });
        }
      })
      .catch(() => {});

    return () => {
      mountedRef.current = false;
      restoringFocusRef.current = false;
      if (pendingSaveTimerRef.current !== null) {
        flushSettingsSave();
      }
      if (scrollTimerRef.current !== null) {
        window.clearTimeout(scrollTimerRef.current);
        scrollTimerRef.current = null;
      }
      for (const tid of focusTimersRef.current) {
        window.clearTimeout(tid);
      }
      focusTimersRef.current = [];
      for (const tid of smartScrollTimersRef.current) {
        window.clearTimeout(tid);
      }
      smartScrollTimersRef.current = [];
      if (webPreviewTimerRef.current !== null) {
        window.clearInterval(webPreviewTimerRef.current);
        webPreviewTimerRef.current = null;
      }
      if (webSpeechRecRef.current) {
        const rec = webSpeechRecRef.current as any;
        rec.onresult = null;
        rec.onerror = null;
        try {
          rec.stop();
        } catch {}
        webSpeechRecRef.current = null;
      }
      cleanupWebAudio();
    };
  }, [cleanupWebAudio, flushSettingsSave, loadSettings, refreshActiveGame, scheduleFocusRestore, syncVoiceState]);

  useEffect(() => {
    if (!isQuickAccessVisible || !settings) return;
    const root = rootRef.current;
    if (!root || typeof MutationObserver === "undefined") return;
    const onGpClassChange = () => {
      if (restoringFocusRef.current) return;
      const gpEl =
        root.querySelector<HTMLElement>("[data-assist-focus].gpfocus, [data-assist-focus] .gpfocus") ||
        root.querySelector<HTMLElement>("[data-assist-focus].gpfocuswithin, [data-assist-focus] .gpfocuswithin");
      const focusEl = gpEl?.closest?.("[data-assist-focus]") as HTMLElement | null;
      const focusId = focusEl?.getAttribute("data-assist-focus") || null;
      if (focusId && focusId !== lastAutoScrolledIdRef.current) {
        recordFocusTarget(focusId);
        triggerSmartScroll(focusId);
      }
    };
    const obs = new MutationObserver(onGpClassChange);
    obs.observe(root, { attributes: true, attributeFilter: ["class"], subtree: true });
    return () => obs.disconnect();
  }, [isQuickAccessVisible, settings !== null, recordFocusTarget, triggerSmartScroll]);

  useEffect(() => {
    const shouldPoll =
      isQuickAccessVisible ||
      voiceState !== "idle" ||
      recordingModeRef.current !== "none" ||
      globalVoiceState !== "idle";
    if (!shouldPoll) return;
    const intervalMs = voiceState === "recording" ? 50 : voiceState === "thinking" ? 350 : 900;
    const pollId = window.setInterval(() => {
      if (recordingModeRef.current !== "web") {
        syncVoiceState();
      }
    }, intervalMs);
    return () => window.clearInterval(pollId);
  }, [isQuickAccessVisible, voiceState, syncVoiceState]);

  useEffect(() => {
    if (!wifiInfo?.active) return;
    const id = window.setInterval(() => {
      getWifiReceiverStatus()
        .then((st) => {
          if (mountedRef.current && !st.active) {
            setWifiInfo(null);
            if (st.last_result) {
              setKeyMessage(st.last_result);
              setEditingKey(false);
              loadSettings();
            }
          }
        })
        .catch(() => {});
    }, 1500);
    return () => window.clearInterval(id);
  }, [wifiInfo?.active, loadSettings]);

  const stopWebLiveHelpers = useCallback(() => {
    if (webPreviewTimerRef.current !== null) {
      window.clearInterval(webPreviewTimerRef.current);
      webPreviewTimerRef.current = null;
    }
    webPreviewBusyRef.current = false;
    webPreviewLastChunksRef.current = 0;
    webPendingLiveChunksRef.current = [];
    webPendingLiveSamplesRef.current = 0;
    webLiveStreamActiveRef.current = false;
    webWsConnectedRef.current = false;
    if (webSpeechRecRef.current) {
      const rec = webSpeechRecRef.current as any;
      rec.onresult = null;
      rec.onerror = null;
      try {
        rec.stop();
      } catch {}
      webSpeechRecRef.current = null;
    }
  }, []);

  const captureUnobstructedScreenViaPeek = useCallback(async () => {
    if (!Boolean(settingsRef.current?.screen_vision_enabled ?? true)) return;
    if (visionPeekRef.current) return;

    const nav = Navigation as any;
    const menuStore =
      (window as any).SteamUIStore?.GetFocusedWindowInstance?.()?.MenuStore ||
      (window as any).MenuStore ||
      null;
    const closeMenus = () => {
      if (typeof nav?.CloseSideMenus === "function") {
        nav.CloseSideMenus();
        return true;
      }
      if (typeof menuStore?.CloseSideMenus === "function") {
        menuStore.CloseSideMenus();
        return true;
      }
      return false;
    };
    const reopenDeckyQam = () => {
      const tab = (QuickAccessTab as any)?.Decky ?? 999;
      if (typeof nav?.OpenQuickAccessMenu === "function") {
        nav.OpenQuickAccessMenu(tab);
        return true;
      }
      if (typeof menuStore?.OpenQuickAccessMenu === "function") {
        menuStore.OpenQuickAccessMenu(tab);
        return true;
      }
      return false;
    };

    const canPeek =
      isQuickAccessVisible &&
      (typeof nav?.CloseSideMenus === "function" || typeof menuStore?.CloseSideMenus === "function") &&
      (typeof nav?.OpenQuickAccessMenu === "function" || typeof menuStore?.OpenQuickAccessMenu === "function");

    if (!canPeek) {
      await Promise.race([
        captureCleanScreenSnapshot().catch(() => ({})),
        new Promise<void>((r) => window.setTimeout(r, 1500)),
      ]);
      return;
    }

    visionPeekRef.current = true;
    const closed = closeMenus();
    try {
      if (closed) {
        const deadline = Date.now() + 260;
        while (Date.now() < deadline && mountedRef.current) {
          if (typeof menuStore?.IsAnySideMenuVisible === "function" && !menuStore.IsAnySideMenuVisible()) {
            break;
          }
          await new Promise<void>((r) => window.setTimeout(r, 40));
        }
        await new Promise<void>((r) => window.setTimeout(r, 180));
      }
      await Promise.race([
        captureCleanScreenSnapshot().catch(() => ({})),
        new Promise<void>((r) => window.setTimeout(r, 1550)),
      ]);
    } finally {
      reopenDeckyQam();
      window.setTimeout(() => {
        if (!mountedRef.current) return;
        try {
          if (typeof menuStore?.IsAnySideMenuVisible === "function" && !menuStore.IsAnySideMenuVisible()) {
            reopenDeckyQam();
          }
        } catch {}
        visionPeekRef.current = false;
        scheduleFocusRestore("voice-btn");
      }, 95);
    }
  }, [isQuickAccessVisible, scheduleFocusRestore]);

  const stopAndSendVoice = useCallback(async () => {
    const mode = recordingModeRef.current;
    if (mode === "none" && voiceState !== "recording" && globalRecordingMode === "none") return;
    voiceActionEpochRef.current += 1;
    webLiveEpochRef.current += 1;
    stopWebLiveHelpers();
    const capturedPreview = liveTranscriptRef.current.trim();
    setPendingTranscript(capturedPreview);
    setThinkingStatus("Transcribing audio...");
    liveTranscriptRef.current = "";
    setLiveTranscript("");
    setMicLevel(0);
    setSpeechDetected(false);

    recordingModeRef.current = "none";
    globalRecordingMode = "none";
    globalVoiceState = "thinking";
    setVoiceState("thinking");
    globalResponseError = null;
    setResponseError(null);
    scrollResponseIntoView();

    const currentSens = Number(settingsRef.current?.mic_sensitivity ?? 75);
    const visionEnabled = Boolean(settingsRef.current?.screen_vision_enabled ?? true);
    const cachedIsGame = Boolean(activeGameRef.current?.is_game);

    const gamePromise = refreshActiveGame();
    let stage1Promise: Promise<{
      ok?: boolean;
      transcript?: string;
      needs_vision?: boolean;
      needs_audio_fallback?: boolean;
      error?: string;
      can_retry_last?: boolean;
    }>;

    if (mode === "web") {
      const chunks = chunksRef.current.slice();
      const rate = audioCtxRef.current?.sampleRate || 48000;
      cleanupWebAudio();
      const { base64, maxWindowLevel, peakLevel } = encodeWav16kBase64(chunks, rate, currentSens);
      if (!capturedPreview && maxWindowLevel < 2 && peakLevel < 3) {
        globalVoiceState = "idle";
        setVoiceState("idle");
        setPendingTranscript("");
        setThinkingStatus("");
        globalCanRetryLastVoice = false;
        globalPendingRetryTranscript = "";
        setCanRetryLastVoice(false);
        const errText = `No microphone audio detected (${Math.max(maxWindowLevel, peakLevel)}% peak). Check SteamOS mic input or raise Mic Sensitivity.`;
        globalResponseError = errText;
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
      globalVoiceState = "idle";
      setVoiceState("idle");
      setPendingTranscript("");
      setThinkingStatus("");
      const stage1Retryable = Boolean(stage1?.can_retry_last);
      globalCanRetryLastVoice = stage1Retryable;
      setCanRetryLastVoice(stage1Retryable);
      const errMsg = stage1?.error || "Voice capture failed.";
      globalResponseError = errMsg;
      setResponseError(errMsg);
      scrollResponseIntoView();
      return;
    }

    let resolvedTranscript = (stage1.transcript || capturedPreview || "").trim();
    if (resolvedTranscript) {
      globalPendingRetryTranscript = resolvedTranscript;
      setPendingTranscript(resolvedTranscript);
    }

    let didCaptureCleanVision = false;
    if (visionEnabled && stage1.needs_vision) {
      setThinkingStatus("Peeking past menu to capture screen...");
      await new Promise<void>((r) => window.setTimeout(r, 150));
      await captureUnobstructedScreenViaPeek();
      didCaptureCleanVision = true;
      setThinkingStatus("Analyzing screen & question...");
    } else {
      setThinkingStatus("Fetching Gemini response...");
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
        globalPendingRetryTranscript = resolvedTranscript;
        setPendingTranscript(resolvedTranscript);
      }
      setThinkingStatus("Screen context needed — peeking cleanly...");
      await new Promise<void>((r) => window.setTimeout(r, 150));
      await captureUnobstructedScreenViaPeek();
      setThinkingStatus("Analyzing screen & question...");
      finalRes = await completeVoiceAssist(
        resolvedTranscript,
        activeGameTitle,
        "",
        gameContextJson,
        true,
        false
      );
    }

    globalVoiceState = "idle";
    setVoiceState("idle");
    setPendingTranscript("");
    setThinkingStatus("");
    if (finalRes?.ok && finalRes.tipData) {
      const nextTip: TipData = {
        ...finalRes.tipData,
        transcript: finalRes.transcript || resolvedTranscript || undefined,
      };
      globalCanRetryLastVoice = false;
      globalPendingRetryTranscript = "";
      setCanRetryLastVoice(false);
      globalResponseTip = nextTip;
      globalResponseError = null;
      setResponseTip(nextTip);
      setResponseError(null);
    } else {
      const retryable = Boolean(finalRes?.can_retry_last ?? resolvedTranscript);
      globalCanRetryLastVoice = retryable;
      setCanRetryLastVoice(retryable);
      const errMsg = finalRes?.error || "Voice capture failed.";
      globalResponseError = errMsg;
      setResponseError(errMsg);
    }
    if (settingsRef.current?.has_api_key) {
      void prewarmLiveWs().catch(() => {});
    }
    scrollResponseIntoView();
  }, [voiceState, cleanupWebAudio, refreshActiveGame, scrollResponseIntoView, stopWebLiveHelpers, captureUnobstructedScreenViaPeek]);

  const attachWebSpeechRecognition = useCallback(() => {
    const SpeechRecCtor = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SpeechRecCtor) return;
    try {
      const rec = new SpeechRecCtor();
      rec.continuous = true;
      rec.interimResults = true;
      rec.lang = "en-US";
      rec.onresult = (ev: any) => {
        if (recordingModeRef.current !== "web") return;
        let text = "";
        for (let i = 0; i < ev.results.length; i++) {
          text += (ev.results[i][0]?.transcript || "") + " ";
        }
        const clean = text.trim();
        if (clean) {
          liveTranscriptRef.current = clean;
          setLiveTranscript(clean);
        }
      };
      rec.onerror = () => {};
      rec.start();
      webSpeechRecRef.current = rec;
    } catch {}
  }, []);

  const handleVoiceToggle = useCallback(async () => {
    if (voiceState === "thinking" || globalVoiceState === "thinking") return;
    if (voiceState === "recording" || recordingModeRef.current !== "none" || globalRecordingMode !== "none") {
      await stopAndSendVoice();
      return;
    }

    voiceActionEpochRef.current += 1;
    globalResponseError = null;
    globalCanRetryLastVoice = false;
    globalPendingRetryTranscript = "";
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
        globalRecordingMode = "native";
        globalVoiceState = "recording";
        if (nativeRes.backend) setVoiceBackend(nativeRes.backend);
        setVoiceState("recording");
        scrollResponseIntoView();
        return;
      }
      if (!nativeRes.fallback_web) {
        const errMsg = nativeRes.error || "Unable to start Steam Deck microphone.";
        globalResponseError = errMsg;
        setResponseError(errMsg);
        scrollResponseIntoView();
        return;
      }
    } catch {}

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!mountedRef.current) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      const ctx = new AudioContext();
      const src = ctx.createMediaStreamSource(stream);
      const proc = ctx.createScriptProcessor(1024, 1, 1);
      const gain = ctx.createGain();
      gain.gain.value = 0;
      const maxWebSamples = (ctx.sampleRate || 48000) * 25;
      const sampleRateNow = ctx.sampleRate || 48000;
      const liveBatchSamples = Math.max(512, Math.floor(sampleRateNow * 0.085));
      webLiveEpochRef.current += 1;
      chunksRef.current = [];
      chunkSamplesRef.current = 0;
      webPreviewLastChunksRef.current = 0;
      webPendingLiveChunksRef.current = [];
      webPendingLiveSamplesRef.current = 0;
      webLiveChainRef.current = Promise.resolve();
      webLiveStreamActiveRef.current = false;
      webWsConnectedRef.current = false;

      proc.onaudioprocess = (e) => {
        if (recordingModeRef.current === "web" && mountedRef.current) {
          const batchEpoch = webLiveEpochRef.current;
          const input = e.inputBuffer.getChannelData(0);
          const copy = new Float32Array(input);
          chunksRef.current.push(copy);
          chunkSamplesRef.current += copy.length;
          while (chunkSamplesRef.current > maxWebSamples && chunksRef.current.length > 1) {
            const dropped = chunksRef.current.shift();
            if (dropped) chunkSamplesRef.current -= dropped.length;
          }
          let sq = 0;
          for (let i = 0; i < input.length; i++) sq += input[i] * input[i];
          const rms = Math.sqrt(sq / Math.max(1, input.length));
          const lvl = Math.min(100, Math.round(rms * 550));
          const activeSens = Number(settingsRef.current?.mic_sensitivity ?? 75);
          const activeGate = calcGateThreshold(activeSens);
          setMicLevel(lvl);
          if (lvl >= activeGate) setSpeechDetected(true);

          webPendingLiveChunksRef.current.push(copy);
          webPendingLiveSamplesRef.current += copy.length;
          if (webPendingLiveSamplesRef.current >= liveBatchSamples) {
            const batch = webPendingLiveChunksRef.current;
            webPendingLiveChunksRef.current = [];
            webPendingLiveSamplesRef.current = 0;
            const pcmB64 = encodePcm16Base64(batch, sampleRateNow);
            if (pcmB64) {
              webLiveChainRef.current = webLiveChainRef.current
                .then(() => {
                  if (
                    recordingModeRef.current !== "web" ||
                    !mountedRef.current ||
                    batchEpoch !== webLiveEpochRef.current
                  ) {
                    return;
                  }
                  return pushWebLivePcm(pcmB64).then((r) => {
                    if (
                      recordingModeRef.current !== "web" ||
                      !mountedRef.current ||
                      batchEpoch !== webLiveEpochRef.current
                    ) {
                      return;
                    }
                    if (typeof r?.ws_connected === "boolean") {
                      webWsConnectedRef.current = r.ws_connected;
                    }
                    const clean = (r?.live_transcript || "").trim();
                    if (clean && clean !== liveTranscriptRef.current) {
                      liveTranscriptRef.current = clean;
                      setLiveTranscript(clean);
                    }
                  });
                })
                .catch(() => {});
            }
          }
        }
      };
      src.connect(proc);
      proc.connect(gain);
      gain.connect(ctx.destination);
      streamRef.current = stream;
      audioCtxRef.current = ctx;
      procRef.current = proc;
      gainRef.current = gain;
      recordingModeRef.current = "web";
      globalRecordingMode = "web";
      globalVoiceState = "recording";
      setVoiceBackend("webaudio");
      setVoiceState("recording");

      void startWebLiveStream()
        .then((r) => {
          if (mountedRef.current && recordingModeRef.current === "web") {
            webLiveStreamActiveRef.current = Boolean(r?.ok);
          }
        })
        .catch(() => {
          webLiveStreamActiveRef.current = false;
        });

      attachWebSpeechRecognition();

      webPreviewTimerRef.current = window.setInterval(() => {
        if (recordingModeRef.current !== "web" || webPreviewBusyRef.current || webWsConnectedRef.current) return;
        if (chunksRef.current.length < 16 || chunksRef.current.length < webPreviewLastChunksRef.current + 12) return;
        const previewEpoch = webLiveEpochRef.current;
        webPreviewLastChunksRef.current = chunksRef.current.length;
        webPreviewBusyRef.current = true;
        const rate = audioCtxRef.current?.sampleRate || 48000;
        const activeSens = Number(settingsRef.current?.mic_sensitivity ?? 75);
        const activeGate = calcGateThreshold(activeSens);
        const { base64, maxWindowLevel, peakLevel } = encodeWav16kBase64(chunksRef.current.slice(-300), rate, activeSens);
        const softFloor = Math.max(2, Math.floor(activeGate / 2));
        if (maxWindowLevel < softFloor && peakLevel < softFloor + 4) {
          webPreviewBusyRef.current = false;
          return;
        }
        transcribeLivePreview(base64, "audio/wav")
          .then((r) => {
            if (
              recordingModeRef.current !== "web" ||
              webWsConnectedRef.current ||
              previewEpoch !== webLiveEpochRef.current
            ) {
              return;
            }
            const clean = (r?.transcript || "").trim();
            if (clean) {
              liveTranscriptRef.current = clean;
              setLiveTranscript(clean);
            }
          })
          .catch(() => {})
          .finally(() => {
            if (previewEpoch === webLiveEpochRef.current) {
              webPreviewBusyRef.current = false;
            }
          });
      }, 320);

      scrollResponseIntoView();
    } catch {
      const errMsg = "Microphone unavailable in Gaming Mode. Check SteamOS mic input in Audio settings.";
      globalResponseError = errMsg;
      setResponseError(errMsg);
      scrollResponseIntoView();
    }
  }, [voiceState, stopAndSendVoice, scrollResponseIntoView, attachWebSpeechRecognition]);

  const handleResetVoice = useCallback(async () => {
    if (
      resettingVoiceRef.current ||
      (voiceState !== "recording" && recordingModeRef.current === "none" && globalRecordingMode === "none")
    ) {
      return;
    }
    resettingVoiceRef.current = true;
    setResettingVoice(true);
    voiceActionEpochRef.current += 1;
    webLiveEpochRef.current += 1;
    globalResponseError = null;
    globalCanRetryLastVoice = false;
    globalPendingRetryTranscript = "";
    setResponseError(null);
    setCanRetryLastVoice(false);
    liveTranscriptRef.current = "";
    setLiveTranscript("");
    setMicLevel(0);
    setSpeechDetected(false);

    try {
      if (recordingModeRef.current === "web") {
        const resetEpoch = webLiveEpochRef.current;
        chunksRef.current = [];
        chunkSamplesRef.current = 0;
        webPreviewLastChunksRef.current = 0;
        webPreviewBusyRef.current = false;
        webPendingLiveChunksRef.current = [];
        webPendingLiveSamplesRef.current = 0;
        webLiveChainRef.current = Promise.resolve();
        webLiveStreamActiveRef.current = false;
        webWsConnectedRef.current = false;
        if (webSpeechRecRef.current) {
          const prevRec = webSpeechRecRef.current as any;
          prevRec.onresult = null;
          prevRec.onerror = null;
          try {
            prevRec.stop();
          } catch {}
          webSpeechRecRef.current = null;
        }
        webLiveChainRef.current = startWebLiveStream()
          .then((r) => {
            if (
              mountedRef.current &&
              recordingModeRef.current === "web" &&
              resetEpoch === webLiveEpochRef.current
            ) {
              webLiveStreamActiveRef.current = Boolean(r?.ok);
            }
          })
          .catch(() => {
            if (resetEpoch === webLiveEpochRef.current) {
              webLiveStreamActiveRef.current = false;
            }
          });
        attachWebSpeechRecognition();
        scrollResponseIntoView();
        return;
      }

      const res = await resetNativeVoiceCapture();
      if (!mountedRef.current) return;
      if (!res.ok) {
        const errMsg = res.error || "Unable to reset microphone capture.";
        globalResponseError = errMsg;
        setResponseError(errMsg);
        globalRecordingMode = "none";
        globalVoiceState = "idle";
        recordingModeRef.current = "none";
        setVoiceState("idle");
      } else {
        recordingModeRef.current = "native";
        globalRecordingMode = "native";
        globalVoiceState = "recording";
        if (res.backend) setVoiceBackend(res.backend);
        setVoiceState("recording");
        scheduleFocusRestore("voice-reset");
      }
    } catch {
      if (mountedRef.current) {
        const errMsg = "Unable to reset voice capture.";
        globalResponseError = errMsg;
        setResponseError(errMsg);
      }
    } finally {
      resettingVoiceRef.current = false;
      if (mountedRef.current) {
        setResettingVoice(false);
        scrollResponseIntoView();
      }
    }
  }, [voiceState, scrollResponseIntoView, attachWebSpeechRecognition, scheduleFocusRestore]);

  const handleRetryLastVoice = useCallback(async () => {
    if (
      retryingLastVoiceRef.current ||
      voiceState !== "idle" ||
      globalVoiceState !== "idle" ||
      !settingsRef.current?.has_api_key
    ) {
      return;
    }
    retryingLastVoiceRef.current = true;
    voiceActionEpochRef.current += 1;
    const visionEnabled = Boolean(settingsRef.current?.screen_vision_enabled ?? true);
    globalVoiceState = "thinking";
    setVoiceState("thinking");
    globalResponseError = null;
    setResponseError(null);
    setPendingTranscript(globalPendingRetryTranscript);
    setThinkingStatus("Retrying your last question...");
    scrollResponseIntoView();

    try {
      const resolvedGame = await refreshActiveGame();
      const activeGameTitle = resolvedGame.is_game ? resolvedGame.title : "";
      const gameContextJson = JSON.stringify(resolvedGame);

      let finalRes = await retryLastVoiceAssist(
        activeGameTitle,
        gameContextJson,
        false,
        visionEnabled
      );

      if (finalRes?.needs_screen_retry && visionEnabled) {
        if (finalRes.transcript) {
          globalPendingRetryTranscript = finalRes.transcript;
          setPendingTranscript(finalRes.transcript);
        }
        setThinkingStatus("Screen context needed — peeking cleanly...");
        await new Promise<void>((r) => window.setTimeout(r, 150));
        await captureUnobstructedScreenViaPeek();
        setThinkingStatus("Analyzing screen & question...");
        finalRes = await retryLastVoiceAssist(
          activeGameTitle,
          gameContextJson,
          true,
          false
        );
      }

      if (!mountedRef.current) return;
      if (finalRes?.ok && finalRes.tipData) {
        const nextTip: TipData = {
          ...finalRes.tipData,
          transcript: finalRes.transcript || globalPendingRetryTranscript || undefined,
        };
        globalCanRetryLastVoice = false;
        globalPendingRetryTranscript = "";
        setCanRetryLastVoice(false);
        globalResponseTip = nextTip;
        globalResponseError = null;
        setResponseTip(nextTip);
        setResponseError(null);
        scheduleFocusRestore("voice-btn");
      } else {
        const retryable = Boolean(finalRes?.can_retry_last);
        globalCanRetryLastVoice = retryable;
        setCanRetryLastVoice(retryable);
        const errMsg = finalRes?.error || "Retry failed. Try asking again.";
        globalResponseError = errMsg;
        setResponseError(errMsg);
        if (retryable) {
          scheduleFocusRestore("voice-retry-last");
        }
      }
    } catch {
      if (mountedRef.current) {
        const errMsg = "Unable to retry last voice question.";
        globalResponseError = errMsg;
        setResponseError(errMsg);
      }
    } finally {
      retryingLastVoiceRef.current = false;
      globalVoiceState = "idle";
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
  }, [voiceState, refreshActiveGame, scrollResponseIntoView, captureUnobstructedScreenViaPeek, scheduleFocusRestore]);

  if (!settings) {
    return (
      <div ref={rootRef}>
        <PanelSection title="Deck Assist">
          <PanelSectionRow>
            <div style={{ padding: "10px 4px", fontSize: 12, color: "#94A3B8" }}>
              Loading Deck Assist...
            </div>
          </PanelSectionRow>
        </PanelSection>
      </div>
    );
  }

  const update = (patch: Record<string, any>, immediate: boolean = false) => {
    const prev = settingsRef.current || settings;
    if (!prev) return;
    const nextProfile = patch.account_profile
      ? { ...(prev.account_profile || {}), ...patch.account_profile }
      : prev.account_profile;
    const next = {
      ...prev,
      ...patch,
      ...(nextProfile ? { account_profile: nextProfile } : {}),
    };
    settingsRef.current = next;
    globalCachedSettings = next;
    globalSettingsDirty = true;
    setSettings(next);

    if (immediate) {
      flushSettingsSave();
    } else {
      if (pendingSaveTimerRef.current !== null) {
        window.clearTimeout(pendingSaveTimerRef.current);
      }
      pendingSaveTimerRef.current = window.setTimeout(() => {
        pendingSaveTimerRef.current = null;
        flushSettingsSave();
      }, 160);
    }
  };

  const handleSaveApiKey = async () => {
    const clean = apiKeyInput.trim();
    if (!clean || keyBusy) return;
    setKeyBusy(true);
    setKeyMessage(null);
    try {
      const res = await saveAndVerifyApiKey(clean);
      if (res.ok) {
        setApiKeyInput("");
        setEditingKey(false);
        setWifiInfo(null);
        setKeyMessage(`Gemini key verified and saved (${res.key_masked || "Active"}).`);
        recordFocusTarget("key-update");
        loadSettings();
        scheduleFocusRestore("key-update");
      } else {
        setKeyMessage(res.error || "Failed to verify Gemini API key.");
      }
    } catch {
      setKeyMessage("Unable to contact plugin backend.");
    } finally {
      setKeyBusy(false);
    }
  };

  const handleClearApiKey = async () => {
    setKeyBusy(true);
    setKeyMessage(null);
    try {
      await clearApiKey();
      setApiKeyInput("");
      setEditingKey(false);
      setKeyMessage("Saved Gemini API key removed.");
      recordFocusTarget("key-wifi");
      loadSettings();
      scheduleFocusRestore("key-wifi");
    } finally {
      setKeyBusy(false);
    }
  };

  const handleToggleWifiReceiver = async () => {
    setKeyBusy(true);
    setKeyMessage(null);
    try {
      if (wifiInfo?.active) {
        await stopWifiKeyReceiver();
        setWifiInfo(null);
        setKeyMessage("Local Wi-Fi key receiver stopped.");
      } else {
        const res = await startWifiKeyReceiver();
        if (res.ok && res.url && res.pin) {
          setWifiInfo({
            active: true,
            url: res.url,
            pin: res.pin,
            qr_rows: res.qr_rows || [],
          });
        } else {
          setKeyMessage(res.error || "Unable to start local Wi-Fi key receiver.");
        }
      }
    } catch {
      setKeyMessage("Unable to contact plugin backend.");
    } finally {
      setKeyBusy(false);
    }
  };

  const hasApiKey = Boolean(settings.has_api_key);
  const showKeyForm = !hasApiKey || editingKey;
  const micSensitivity = Number(settings.mic_sensitivity ?? 75);
  const gateThreshold = calcGateThreshold(micSensitivity);
  const activeStyleValue = settings.account_profile?.assistant_style || "concise";
  const activeSpoilerValue = settings.account_profile?.spoiler_policy || "balanced";
  const activeStyleMeta =
    STYLE_OPTION_INFO.find((opt) => opt.value === activeStyleValue) || STYLE_OPTION_INFO[0];
  const activeSpoilerMeta =
    SPOILER_OPTION_INFO.find((opt) => opt.value === activeSpoilerValue) || SPOILER_OPTION_INFO[1];

  const containerBorder = responseError
    ? "1px solid rgba(251, 113, 133, 0.45)"
    : voiceState === "recording"
    ? "1px solid rgba(56, 189, 248, 0.65)"
    : voiceState === "thinking"
    ? "1px solid rgba(251, 191, 36, 0.55)"
    : responseTip
    ? "1px solid rgba(56, 189, 248, 0.30)"
    : "1px solid rgba(148, 163, 184, 0.20)";

  return (
    <div
      ref={rootRef}
      onFocusCapture={(e) => {
        const focusEl = (e.target as HTMLElement | null)?.closest?.("[data-assist-focus]");
        const focusId = focusEl?.getAttribute("data-assist-focus") || null;
        const prevId = lastFocusIdRef.current;
        recordFocusTarget(focusId);
        triggerSmartScroll(focusId, false, prevId);
      }}
      onPointerDownCapture={(e) => {
        const focusEl = (e.target as HTMLElement | null)?.closest?.("[data-assist-focus]");
        const focusId = focusEl?.getAttribute("data-assist-focus") || null;
        recordFocusTarget(focusId);
      }}
    >
      <style>{`
        .da-response-card {
          width: 100%;
          box-sizing: border-box;
          background: #0D1420;
          border-radius: 10px;
          overflow: hidden;
          box-shadow: 0 8px 20px rgba(0, 0, 0, 0.35);
          margin-top: 10px;
          margin-bottom: 8px;
          outline: none !important;
          transition: border-color 120ms ease, box-shadow 120ms ease;
        }
        .da-response-card:focus,
        .da-response-card.gpfocus,
        .da-response-card.gpfocuswithin,
        .da-response-card[data-focused="true"] {
          border-color: #38BDF8 !important;
          box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.28), 0 8px 20px rgba(0, 0, 0, 0.42) !important;
        }
        .da-context-card {
          width: 100%;
          box-sizing: border-box;
          margin-top: 0;
          margin-bottom: 4px;
          padding: 7px 10px !important;
          min-height: unset !important;
          height: auto !important;
          text-align: left !important;
          border-radius: 8px !important;
          background: rgba(15, 23, 42, 0.72) !important;
          border: 1px solid rgba(148, 163, 184, 0.18) !important;
          color: #94A3B8 !important;
          font-size: 9.5px !important;
          line-height: 1.35 !important;
          white-space: normal !important;
          transition: border-color 120ms ease, box-shadow 120ms ease;
        }
        .da-context-card:focus,
        .da-context-card.gpfocus,
        .da-context-card.gpfocuswithin {
          border: 2px solid #38BDF8 !important;
          box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.24) !important;
          outline: none !important;
        }
      `}</style>
      <PanelSection title="Deck Assist">
        <PanelSectionRow>
          <div data-assist-focus="voice-btn" style={{ width: "100%" }}>
            <ButtonItem
              layout="below"
              disabled={!hasApiKey || voiceState === "thinking"}
              onClick={() => void handleVoiceToggle()}
            >
              {voiceState === "recording"
                ? "Stop & Send"
                : voiceState === "thinking"
                ? "Thinking..."
                : "Ask Gemini by Voice"}
            </ButtonItem>
          </div>
        </PanelSectionRow>

        {voiceState === "recording" && (
          <PanelSectionRow>
            <div data-assist-focus="voice-reset" style={{ width: "100%" }}>
              <ButtonItem
                layout="below"
                disabled={resettingVoice}
                onClick={() => void handleResetVoice()}
              >
                {resettingVoice ? "Resetting Mic..." : "Retry Voice"}
              </ButtonItem>
            </div>
          </PanelSectionRow>
        )}

        {voiceState === "idle" && Boolean(responseError) && canRetryLastVoice && (
          <PanelSectionRow>
            <div data-assist-focus="voice-retry-last" style={{ width: "100%" }}>
              <ButtonItem
                layout="below"
                disabled={!hasApiKey || voiceState !== "idle"}
                onClick={() => void handleRetryLastVoice()}
              >
                Retry Last Question
              </ButtonItem>
            </div>
          </PanelSectionRow>
        )}

        <PanelSectionRow>
          <Focusable
            ref={responseBoxRef}
            data-assist-focus="response-card"
            className="da-response-card"
            focusClassName="gpfocus"
            noFocusRing={true}
            tabIndex={0}
            data-focused={responseFocused ? "true" : "false"}
            onFocus={() => setResponseFocused(true)}
            onBlur={() => setResponseFocused(false)}
            onGamepadFocus={() => {
              setResponseFocused(true);
              const prevId = lastFocusIdRef.current;
              recordFocusTarget("response-card");
              triggerSmartScroll("response-card", false, prevId);
            }}
            onGamepadBlur={() => setResponseFocused(false)}
            onGamepadDirection={(evt: any) => {
              const btn = evt?.detail?.button;
              if (btn === 10 || btn === 9) {
                const dir = btn === 10 ? 1 : -1;
                if (stepResponseReadingScroll(rootRef.current, responseBoxRef.current, dir)) {
                  evt.preventDefault?.();
                  evt.stopPropagation?.();
                  return true as any;
                }
              }
              return false as any;
            }}
            onActivate={(evt: CustomEvent) => {
              if (stepResponseReadingScroll(rootRef.current, responseBoxRef.current, 1)) {
                evt.preventDefault?.();
                evt.stopPropagation?.();
              } else {
                smartScrollQamTarget(rootRef.current, "response-card", null, false, "voice-btn");
              }
            }}
            onKeyDown={(e: any) => {
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                const dir = e.key === "ArrowDown" ? 1 : -1;
                if (stepResponseReadingScroll(rootRef.current, responseBoxRef.current, dir)) {
                  e.preventDefault();
                  e.stopPropagation();
                }
              }
            }}
            style={{
              border: containerBorder,
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 8,
                padding: "10px 12px",
                background: "#131C2D",
                borderBottom: "1px solid rgba(148, 163, 184, 0.14)",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
                <span style={{ color: voiceState === "thinking" ? "#FBBF24" : "#38BDF8", display: "flex", flexShrink: 0 }}>
                  <GeminiStarSvg size={14} />
                </span>
                <span
                  style={{
                    fontSize: 12,
                    fontWeight: 600,
                    color: "#F8FAFC",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                >
                  {voiceState === "recording"
                    ? "Listening via Mic"
                    : voiceState === "thinking"
                    ? "Analyzing Question..."
                    : responseTip?.title || "Assistant Response"}
                </span>
              </div>

              <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
                {voiceState === "recording" && voiceBackend ? (
                  <span style={{ fontSize: 10, color: "#7DD3FC" }}>{voiceBackend}</span>
                ) : responseTip?.category ? (
                  <span style={{ fontSize: 10, color: "#94A3B8" }}>{responseTip.category}</span>
                ) : null}
              </div>
            </div>

            <div
              style={{
                padding: "6px 12px",
                background: "#0B111C",
                borderBottom: "1px solid rgba(148, 163, 184, 0.10)",
                fontSize: 10.5,
                color: "#94A3B8",
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
            >
              {responseTip && voiceState === "idle"
                ? responseTip.contextScope === "general"
                  ? activeGame.is_game
                    ? `General answer · Active game: ${responseTip.gameTitle || activeGame.title}${responseTip.usedVision ? " · Vision" : ""}`
                    : `General answer · SteamOS Home${responseTip.usedVision ? " · Vision" : ""}`
                  : `Context: ${responseTip.gameTitle || activeGame.title}${responseTip.usedVision ? " · Vision" : ""}`
                : activeGame.is_game
                  ? `Game context: ${activeGame.title}${
                      typeof activeGame.playtimeHours === "number" ? ` · ${activeGame.playtimeHours.toFixed(1)}h` : ""
                    }${
                      activeGame.achievementsTotal ? ` · ${activeGame.achievementsUnlocked ?? 0}/${activeGame.achievementsTotal} ach` : ""
                    }${Boolean(settings.screen_vision_enabled ?? true) ? " · Vision" : ""}`
                  : `Context: SteamOS Home (General)${Boolean(settings.screen_vision_enabled ?? true) ? " · Vision" : ""}`}
            </div>

            <div style={{ padding: "12px", display: "flex", flexDirection: "column", gap: 10 }}>
              {responseError && (
                <div
                  style={{
                    background: "rgba(136, 19, 55, 0.35)",
                    border: "1px solid rgba(251, 113, 133, 0.35)",
                    borderRadius: 7,
                    padding: "9px 11px",
                    fontSize: 11,
                    lineHeight: 1.48,
                    color: "#FECDD3",
                  }}
                >
                  {responseError}
                </div>
              )}

              {voiceState === "recording" ? (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      fontSize: 10.5,
                    }}
                  >
                    <span
                      style={{
                        fontWeight: 600,
                        color: liveTranscript
                          ? "#6EE7B7"
                          : speechDetected || micLevel >= gateThreshold
                          ? "#7DD3FC"
                          : "#94A3B8",
                      }}
                    >
                      {liveTranscript
                        ? "Words captured"
                        : speechDetected || micLevel >= gateThreshold
                        ? "Capturing speech..."
                        : "Speak into mic..."}
                    </span>
                    <span style={{ fontFamily: "monospace", color: "#94A3B8", whiteSpace: "nowrap" }}>
                      {micLevel}% · Gate {gateThreshold}%
                    </span>
                  </div>

                  <div
                    style={{
                      position: "relative",
                      width: "100%",
                      height: 5,
                      borderRadius: 99,
                      background: "#070B12",
                      overflow: "hidden",
                      border: "1px solid rgba(148, 163, 184, 0.16)",
                    }}
                  >
                    <div
                      style={{
                        width: `${Math.min(100, Math.max(0, micLevel))}%`,
                        height: "100%",
                        background: liveTranscript || speechDetected || micLevel >= gateThreshold ? "#34D399" : "#38BDF8",
                        transition: "width 40ms linear",
                      }}
                    />
                    <div
                      style={{
                        position: "absolute",
                        top: 0,
                        bottom: 0,
                        left: `${gateThreshold}%`,
                        width: 2,
                        background: "#FBBF24",
                      }}
                    />
                  </div>

                  <div
                    style={{
                      background: "#070B12",
                      border: "1px solid rgba(56, 189, 248, 0.32)",
                      borderRadius: 7,
                      padding: "9px 10px",
                      minHeight: 46,
                      fontSize: 12,
                      lineHeight: 1.48,
                      color: liveTranscript ? "#F8FAFC" : "#94A3B8",
                    }}
                  >
                    {liveTranscript
                      ? `“${liveTranscript}”`
                      : "Start speaking — captured words appear here in real time so you can verify your question before tapping Stop & Send."}
                  </div>
                </div>
              ) : voiceState === "thinking" ? (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {pendingTranscript && (
                    <div
                      style={{
                        background: "rgba(7, 11, 18, 0.8)",
                        border: "1px solid rgba(148, 163, 184, 0.14)",
                        borderRadius: 7,
                        padding: "8px 10px",
                        fontSize: 11,
                        lineHeight: 1.45,
                        color: "#CBD5E1",
                      }}
                    >
                      <span style={{ color: "#94A3B8" }}>You asked: </span>“{pendingTranscript}”
                    </div>
                  )}
                  <div style={{ fontSize: 12, lineHeight: 1.5, color: "#FDE68A" }}>
                    {thinkingStatus ||
                      (pendingTranscript
                        ? "Fetching Gemini response..."
                        : "Transcribing audio...")}
                  </div>
                </div>
              ) : responseTip ? (
                <>
                  {responseTip.transcript && (
                    <div
                      style={{
                        background: "rgba(7, 11, 18, 0.8)",
                        border: "1px solid rgba(148, 163, 184, 0.14)",
                        borderRadius: 7,
                        padding: "8px 10px",
                        fontSize: 11,
                        lineHeight: 1.45,
                        color: "#CBD5E1",
                      }}
                    >
                      <span style={{ color: "#94A3B8" }}>You asked: </span>“{responseTip.transcript}”
                    </div>
                  )}

                  <div style={{ fontSize: 12.5, lineHeight: 1.52, color: "#F1F5F9" }}>
                    {responseTip.tip}
                  </div>

                  {responseTip.actionCue && (
                    <div
                      style={{
                        borderTop: "1px solid rgba(148, 163, 184, 0.14)",
                        paddingTop: 9,
                        fontSize: 11,
                        fontWeight: 500,
                        lineHeight: 1.45,
                        color: "#6EE7B7",
                      }}
                    >
                      {responseTip.actionCue}
                    </div>
                  )}
                </>
              ) : (
                <div style={{ fontSize: 11.5, lineHeight: 1.48, color: "#94A3B8" }}>
                  {hasApiKey
                    ? "Your voice answers will appear in this container. Tap Ask Gemini by Voice above to start."
                    : "Add your Gemini API key below to start asking voice questions."}
                </div>
              )}
            </div>
          </Focusable>
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Gemini API Key">
        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              boxSizing: "border-box",
              padding: "9px 11px",
              marginTop: 2,
              marginBottom: 8,
              borderRadius: 8,
              background: hasApiKey ? "rgba(6, 78, 59, 0.25)" : "rgba(120, 53, 15, 0.22)",
              border: hasApiKey ? "1px solid rgba(52, 211, 153, 0.30)" : "1px solid rgba(251, 191, 36, 0.30)",
              fontSize: 12,
              fontWeight: 500,
              color: hasApiKey ? "#6EE7B7" : "#FDE68A",
            }}
          >
            {hasApiKey
              ? `Gemini Key Active (${settings.key_masked || "Configured"})`
              : "Connect your free Gemini API key to activate"}
          </div>
        </PanelSectionRow>

        {hasApiKey && (
          <>
            <PanelSectionRow>
              <div data-assist-focus="key-update" style={{ width: "100%" }}>
                <ButtonItem layout="below" onClick={() => setEditingKey((v) => !v)}>
                  {editingKey ? "Cancel Update" : "Update API Key"}
                </ButtonItem>
              </div>
            </PanelSectionRow>
            <PanelSectionRow>
              <div data-assist-focus="key-remove" style={{ width: "100%" }}>
                <ButtonItem layout="below" disabled={keyBusy} onClick={() => void handleClearApiKey()}>
                  Remove Key
                </ButtonItem>
              </div>
            </PanelSectionRow>
          </>
        )}

        {showKeyForm && (
          <>
            <PanelSectionRow>
              <div
                style={{
                  width: "100%",
                  boxSizing: "border-box",
                  padding: "9px 11px",
                  marginTop: 4,
                  marginBottom: 10,
                  borderRadius: 8,
                  background: "rgba(15, 23, 42, 0.72)",
                  border: "1px solid rgba(148, 163, 184, 0.20)",
                  fontSize: 11,
                  lineHeight: 1.48,
                  color: "#E2E8F0",
                }}
              >
                Create your Gemini API key on a Phone, PC, or Desktop browser, then scan the QR code or type the local Wi-Fi URL below (Gaming Mode&apos;s built-in browser blocks Google AI Studio).
              </div>
            </PanelSectionRow>
            <PanelSectionRow>
              <div data-assist-focus="key-wifi" style={{ width: "100%" }}>
                <ButtonItem layout="below" disabled={keyBusy} onClick={() => void handleToggleWifiReceiver()}>
                  {wifiInfo?.active ? "Stop Wi-Fi Setup" : "Wi-Fi Key Setup (QR)"}
                </ButtonItem>
              </div>
            </PanelSectionRow>
            {wifiInfo?.active && (
              <PanelSectionRow>
                <div
                  ref={wifiCardRef}
                  style={{
                    width: "100%",
                    boxSizing: "border-box",
                    marginTop: 10,
                    marginBottom: 12,
                    background: "rgba(13, 20, 32, 0.96)",
                    border: "1px solid rgba(56, 189, 248, 0.35)",
                    borderRadius: 10,
                    padding: "12px",
                    display: "flex",
                    flexDirection: "column",
                    alignItems: "center",
                    gap: 10,
                    textAlign: "center",
                  }}
                >
                  <div style={{ color: "#7DD3FC", fontWeight: 700, fontSize: 11.5 }}>
                    Scan QR Code or Type URL (Same Wi-Fi)
                  </div>

                  {wifiInfo.qr_rows && wifiInfo.qr_rows.length > 0 && (
                    <div
                      style={{
                        background: "#FFFFFF",
                        padding: 9,
                        borderRadius: 8,
                        display: "inline-flex",
                        alignItems: "center",
                        justifyContent: "center",
                      }}
                    >
                      <QrCodeSvg rows={wifiInfo.qr_rows} size={138} />
                    </div>
                  )}

                  <div style={{ width: "100%" }}>
                    <div style={{ fontSize: 10.5, color: "#94A3B8", marginBottom: 5 }}>
                      Or open this URL in your phone/PC browser:
                    </div>
                    <div
                      style={{
                        boxSizing: "border-box",
                        background: "#070B12",
                        border: "1px solid rgba(148, 163, 184, 0.22)",
                        borderRadius: 6,
                        padding: "8px 10px",
                        fontFamily: "monospace",
                        fontSize: 10.5,
                        color: "#F8FAFC",
                        wordBreak: "break-all",
                      }}
                    >
                      {wifiInfo.url}
                    </div>
                  </div>

                  <div style={{ fontSize: 10, color: "#94A3B8" }}>
                    Auto-closes after saving (5m timeout)
                  </div>
                </div>
              </PanelSectionRow>
            )}
            <PanelSectionRow>
              <div data-assist-focus="key-input" style={{ width: "100%" }}>
                <TextField
                  label="Gemini API Key"
                  bIsPassword={true}
                  bShowClearAction={true}
                  value={apiKeyInput}
                  placeholder="AIza..."
                  onChange={(e: any) => setApiKeyInput(e.target.value)}
                />
              </div>
            </PanelSectionRow>
            <PanelSectionRow>
              <div data-assist-focus="key-save" style={{ width: "100%" }}>
                <ButtonItem
                  layout="below"
                  disabled={keyBusy || !apiKeyInput.trim()}
                  onClick={() => void handleSaveApiKey()}
                >
                  {keyBusy ? "Verifying..." : "Save & Verify Key"}
                </ButtonItem>
              </div>
            </PanelSectionRow>
          </>
        )}

        {keyMessage && (
          <PanelSectionRow>
            <div
              style={{
                width: "100%",
                boxSizing: "border-box",
                marginTop: 8,
                marginBottom: 4,
                padding: "8px 10px",
                borderRadius: 8,
                background: "rgba(15, 23, 42, 0.72)",
                border: "1px solid rgba(148, 163, 184, 0.20)",
                fontSize: 11,
                lineHeight: 1.45,
                color: "#E2E8F0",
              }}
            >
              {keyMessage}
            </div>
          </PanelSectionRow>
        )}
      </PanelSection>

      <FlexPanelSection
        title={
          <Focusable
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              width: "100%",
              gap: 8,
            }}
          >
            <span>Voice &amp; Preferences</span>
            <div data-assist-focus="prefs-info" style={{ display: "inline-flex" }}>
              <DialogButton
                onClick={() => {
                  recordFocusTarget("prefs-info");
                  showModal(
                    <PreferencesGuideModal
                      initialStyle={activeStyleValue}
                      initialSpoiler={activeSpoilerValue}
                      initialVision={Boolean(settings.screen_vision_enabled ?? true)}
                      onSelectStyle={(style) =>
                        update({ account_profile: { assistant_style: style }, last_focused_id: "prefs-info" }, true)
                      }
                      onSelectSpoiler={(spoiler) =>
                        update({ account_profile: { spoiler_policy: spoiler }, last_focused_id: "prefs-info" }, true)
                      }
                      onToggleVision={(enabled) =>
                        update({ screen_vision_enabled: enabled, last_focused_id: "prefs-info" }, true)
                      }
                    />
                  );
                }}
                style={{
                  minWidth: 0,
                  width: "auto",
                  padding: "2px 8px",
                  minHeight: 22,
                  height: 22,
                  fontSize: 10.5,
                  lineHeight: 1,
                }}
              >
                ? Guide
              </DialogButton>
            </div>
          </Focusable>
        }
      >
        <PanelSectionRow>
          <div data-assist-focus="mic-sensitivity" style={{ width: "100%" }}>
            <SliderField
              label="Mic Sensitivity"
              description={`Gate ${gateThreshold}% · Higher picks up softer voice`}
              value={micSensitivity}
              min={0}
              max={100}
              step={1}
              showValue={true}
              valueSuffix="%"
              onChange={(val: any) => {
                recordFocusTarget("mic-sensitivity");
                update({ mic_sensitivity: val, last_focused_id: "mic-sensitivity" }, false);
              }}
            />
          </div>
        </PanelSectionRow>
        {micSensitivity !== 75 && (
          <PanelSectionRow>
            <div data-assist-focus="mic-reset" style={{ width: "100%" }}>
              <ButtonItem
                layout="below"
                onClick={() => {
                  recordFocusTarget("mic-sensitivity");
                  update({ mic_sensitivity: 75, last_focused_id: "mic-sensitivity" }, true);
                  scheduleFocusRestore("mic-sensitivity");
                }}
              >
                Reset to 75%
              </ButtonItem>
            </div>
          </PanelSectionRow>
        )}
        <PanelSectionRow>
          <div data-assist-focus="assistant-style" style={{ width: "100%" }}>
            <DropdownItem
              label="Assistant Style"
              description={activeStyleMeta.shortDesc}
              rgOptions={STYLE_OPTION_INFO.map((opt) => ({ data: opt.value, label: opt.label }))}
              selectedOption={activeStyleValue}
              onChange={(opt: any) => {
                recordFocusTarget("assistant-style");
                update({ account_profile: { assistant_style: opt.data }, last_focused_id: "assistant-style" }, true);
                scheduleFocusRestore("assistant-style");
              }}
            />
          </div>
        </PanelSectionRow>
        <PanelSectionRow>
          <div data-assist-focus="spoiler-guard" style={{ width: "100%" }}>
            <DropdownItem
              label="Spoiler Guard"
              description={activeSpoilerMeta.shortDesc}
              rgOptions={SPOILER_OPTION_INFO.map((opt) => ({ data: opt.value, label: opt.label }))}
              selectedOption={activeSpoilerValue}
              onChange={(opt: any) => {
                recordFocusTarget("spoiler-guard");
                update({ account_profile: { spoiler_policy: opt.data }, last_focused_id: "spoiler-guard" }, true);
                scheduleFocusRestore("spoiler-guard");
              }}
            />
          </div>
        </PanelSectionRow>
        <PanelSectionRow>
          <div data-assist-focus="screen-vision" style={{ width: "100%" }}>
            <ToggleField
              label="Screen Vision Context"
              description="Smart peek: briefly hides menu only when your question needs screen context"
              checked={Boolean(settings.screen_vision_enabled ?? true)}
              onChange={(val: any) => {
                recordFocusTarget("screen-vision");
                update({ screen_vision_enabled: Boolean(val), last_focused_id: "screen-vision" }, true);
                scheduleFocusRestore("screen-vision");
              }}
            />
          </div>
        </PanelSectionRow>
        <PanelSectionRow>
          <div
            ref={steamContextRef}
            data-assist-focus="steam-context"
            style={{ width: "100%", paddingTop: 14, marginTop: 4 }}
          >
            <DialogButton
              className="da-context-card"
              onClick={() => {
                recordFocusTarget("steam-context");
                triggerSmartScroll("steam-context", true);
              }}
            >
              <div style={{ color: "#E2E8F0", fontWeight: 600, fontSize: 10, lineHeight: 1.35, marginBottom: 2 }}>
                Detected Steam Context: {activeGame.title}
              </div>
              <div style={{ whiteSpace: "normal", fontSize: 9.5, lineHeight: 1.35, color: "#94A3B8" }}>
                {[
                  activeGame.deckVerified ? `Deck ${activeGame.deckVerified}` : "",
                  activeGame.protonVersion || "",
                  activeGame.richPresence || "",
                  activeGame.performance?.fpsLimit ? `${activeGame.performance.fpsLimit} FPS` : "",
                  typeof activeGame.performance?.batteryPct === "number" ? `${activeGame.performance.batteryPct}% bat` : "",
                  typeof activeGame.performance?.apuTempC === "number" ? `${activeGame.performance.apuTempC}°C` : "",
                ]
                  .filter(Boolean)
                  .join(" · ") || "Monitoring active Steam session & hardware telemetry"}
              </div>
            </DialogButton>
          </div>
        </PanelSectionRow>
      </FlexPanelSection>
      <div style={{ height: 84 }} aria-hidden="true" />
    </div>
  );
}

export default definePlugin(() => {
  return {
    name: "Deck Assist",
    content: <QuickAccessSettings />,
    icon: <GeminiStarSvg size={18} />,
  };
});
