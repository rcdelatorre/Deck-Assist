import React, { useCallback, useEffect, useRef, useState } from "react";
import { definePlugin, useQuickAccessVisible } from "@decky/api";
import { PanelSection, PanelSectionRow } from "@decky/ui";
import {
  clearProviderKey,
  detectActiveGame,
  getSettings,
  getWifiReceiverStatus,
  saveAndVerifyProviderKey,
  saveSettings,
  startWifiKeyReceiver,
  stopWifiKeyReceiver,
} from "./api";
import { ApiKeySection } from "./components/ApiKeySection";
import { DeckAssistLogoSvg } from "./components/Icons";
import { PreferencesSection } from "./components/PreferencesSection";
import { VoiceControlSection } from "./components/VoiceControlSection";
import { useQamFocusNavigation } from "./hooks/useQamFocusNavigation";
import { useVoiceAssistantActions } from "./hooks/useVoiceAssistantActions";
import { qamStore } from "./state/qamStore";
import {
  type ActiveGameInfo,
  type AnswerProviderId,
  PROVIDER_SPECS,
  type PluginSettingsData,
  type PluginSettingsPatch,
  type WifiInfo,
} from "./types";
import { calcGateThreshold } from "./utils/audio";
import { smartScrollQamTarget, stepResponseReadingScroll } from "./utils/qamScroll";
import { collectSteamClientContext } from "./utils/steamClient";

const QAM_PLUGIN_CSS = `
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
    font-size: 11px !important;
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

  .da-provider-track {
    width: 100% !important;
    max-width: 100% !important;
    min-width: 0 !important;
    box-sizing: border-box !important;
    display: grid !important;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: 4px;
    padding: 4px;
    border-radius: 10px;
    background: rgba(9, 14, 23, 0.94);
    border: 1px solid rgba(148, 163, 184, 0.22);
    overflow: hidden;
  }

  .da-provider-seg {
    width: 100% !important;
    max-width: 100% !important;
    min-width: 0 !important;
    box-sizing: border-box !important;
    min-height: 0 !important;
    height: auto !important;
    margin: 0 !important;
    padding: 7px 8px !important;
    border-radius: 7px !important;
    background: transparent !important;
    border: 1.5px solid transparent !important;
    box-shadow: none !important;
    text-align: left !important;
    color: #CBD5E1 !important;
    cursor: pointer;
    user-select: none;
    overflow: hidden !important;
    outline: none !important;
    transition: background-color 120ms ease, border-color 120ms ease, box-shadow 120ms ease;
  }

  .da-provider-seg.da-provider-seg-active {
    background: rgba(30, 58, 95, 0.72) !important;
    border-color: rgba(56, 189, 248, 0.45) !important;
    box-shadow: inset 0 1px 0 rgba(125, 211, 252, 0.14) !important;
    color: #F8FAFC !important;
  }

  .da-provider-seg:focus,
  .da-provider-seg.gpfocus,
  .da-provider-seg.gpfocuswithin {
    background: rgba(56, 189, 248, 0.16) !important;
    border-color: #38BDF8 !important;
    box-shadow: inset 0 0 0 1px rgba(56, 189, 248, 0.50) !important;
    outline: none !important;
  }

  .da-provider-seg.da-provider-seg-active:focus,
  .da-provider-seg.da-provider-seg-active.gpfocus,
  .da-provider-seg.da-provider-seg-active.gpfocuswithin {
    background: rgba(30, 64, 110, 0.88) !important;
    border-color: #38BDF8 !important;
    box-shadow: inset 0 0 0 1px rgba(125, 211, 252, 0.55) !important;
    outline: none !important;
  }

  @media (prefers-reduced-motion: reduce) {
    .da-response-card,
    .da-context-card,
    .da-provider-seg {
      transition: none !important;
    }
  }
`;

function QuickAccessSettings() {
  const [settings, setSettings] = useState<PluginSettingsData | null>(qamStore.cachedSettings);
  const [activeGame, setActiveGame] = useState<ActiveGameInfo>(qamStore.activeGame);
  const [editingKey, setEditingKey] = useState(false);
  const [keyInput, setKeyInput] = useState("");
  const [keyBusy, setKeyBusy] = useState(false);
  const [keyStatusMessage, setKeyStatusMessage] = useState<string | null>(null);
  const [wifiInfo, setWifiInfo] = useState<WifiInfo | null>(null);
  const [responseFocused, setResponseFocused] = useState<boolean>(false);

  const settingsRef = useRef<PluginSettingsData | null>(qamStore.cachedSettings);
  const activeGameRef = useRef<ActiveGameInfo>(qamStore.activeGame);
  const pendingSaveTimerRef = useRef<number | null>(null);
  const saveInFlightRef = useRef<boolean>(false);
  const pendingResaveRef = useRef<boolean>(false);

  const rootRef = useRef<HTMLDivElement | null>(null);
  const responseBoxRef = useRef<HTMLDivElement | null>(null);
  const wifiCardRef = useRef<HTMLDivElement | null>(null);
  const steamContextRef = useRef<HTMLDivElement | null>(null);
  const wasVisibleRef = useRef<boolean>(false);
  const mountedRef = useRef<boolean>(true);

  const isQuickAccessVisible = typeof useQuickAccessVisible === "function" ? useQuickAccessVisible() : true;
  const hasSettings = settings !== null;
  const hasGeminiKey = Boolean(settings?.has_api_key || settings?.provider_status?.gemini?.has_key);

  const {
    lastFocusIdRef,
    scrollResponseIntoView,
    triggerSmartScroll,
    scheduleFocusRestore,
    recordFocusTarget,
    cleanupFocusTimers,
  } = useQamFocusNavigation({
    mountedRef,
    settingsRef,
    isQuickAccessVisible,
    hasSettings,
    rootRef,
    responseBoxRef,
    wifiCardRef,
    steamContextRef,
  });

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
    qamStore.settingsDirty = false;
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

  const loadSettings = useCallback(() => {
    getSettings()
      .then((s) => {
        if (!s || typeof s !== "object") return;
        if (qamStore.settingsDirty && settingsRef.current) {
          const merged: PluginSettingsData = {
            ...s,
            ...settingsRef.current,
            has_api_key: s.has_api_key,
            key_masked: s.key_masked,
            provider_status: s.provider_status,
            account_profile: {
              ...s.account_profile,
              ...settingsRef.current.account_profile,
            },
          };
          settingsRef.current = merged;
          qamStore.cachedSettings = merged;
          setSettings(merged);
          return;
        }
        settingsRef.current = s;
        qamStore.cachedSettings = s;
        if (!qamStore.lastFocusedId && typeof s.last_focused_id === "string" && s.last_focused_id) {
          qamStore.lastFocusedId = s.last_focused_id;
        }
        setSettings(s);
      })
      .catch(() => {});
  }, []);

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
        qamStore.activeGame = info;
        activeGameRef.current = info;
        setActiveGame(info);
        return info;
      }
    } catch (err) {
      console.warn("[DeckAssist] detectActiveGame failed, using SteamUI fallback:", err);
    }
    if (fe.title) {
      const info: ActiveGameInfo = { ...fe, title: fe.title, appid: Number(fe.appid || 0), is_game: true };
      qamStore.activeGame = info;
      activeGameRef.current = info;
      setActiveGame(info);
      return info;
    }
    return activeGameRef.current;
  }, []);

  const {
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
    disposeVoiceActions,
  } = useVoiceAssistantActions({
    mountedRef,
    isQuickAccessVisible,
    settingsRef,
    activeGameRef,
    hasApiKey: hasGeminiKey,
    refreshActiveGame,
    scrollResponseIntoView,
    scheduleFocusRestore,
  });

  useEffect(() => {
    const justShown = isQuickAccessVisible && !wasVisibleRef.current;
    wasVisibleRef.current = isQuickAccessVisible;
    if (justShown) {
      void refreshActiveGame();
      scheduleFocusRestore();
    }
  }, [isQuickAccessVisible, refreshActiveGame, scheduleFocusRestore]);

  useEffect(() => {
    if (!wifiInfo?.active) return;
    const tid = window.setTimeout(() => {
      smartScrollQamTarget(rootRef.current, "key-wifi", wifiCardRef.current, false);
    }, 60);
    return () => window.clearTimeout(tid);
  }, [wifiInfo?.active, wifiInfo?.provider]);

  useEffect(() => {
    if (!isQuickAccessVisible) return;
    const id = window.setInterval(() => {
      void refreshActiveGame();
    }, 8000);
    return () => window.clearInterval(id);
  }, [isQuickAccessVisible, refreshActiveGame]);

  useEffect(() => {
    mountedRef.current = true;
    loadSettings();
    syncVoiceState();
    void refreshActiveGame();
    scheduleFocusRestore();
    getWifiReceiverStatus()
      .then((st) => {
        if (mountedRef.current && st.active) {
          setWifiInfo({
            active: true,
            provider: st.provider || "gemini",
            url: st.url,
            pin: st.pin,
            qr_rows: st.qr_rows || [],
          });
        }
      })
      .catch(() => {});

    return () => {
      mountedRef.current = false;
      if (pendingSaveTimerRef.current !== null) {
        flushSettingsSave();
      }
      cleanupFocusTimers();
      disposeVoiceActions();
    };
  }, [
    cleanupFocusTimers,
    disposeVoiceActions,
    flushSettingsSave,
    loadSettings,
    refreshActiveGame,
    scheduleFocusRestore,
    syncVoiceState,
  ]);

  useEffect(() => {
    if (!wifiInfo?.active) return;
    const id = window.setInterval(() => {
      getWifiReceiverStatus()
        .then((st) => {
          if (mountedRef.current && !st.active) {
            setWifiInfo(null);
            if (st.last_result) {
              setKeyStatusMessage(st.last_result);
              setEditingKey(false);
              loadSettings();
            }
          }
        })
        .catch(() => {});
    }, 1500);
    return () => window.clearInterval(id);
  }, [wifiInfo?.active, wifiInfo?.provider, loadSettings]);

  if (!settings) {
    return (
      <div ref={rootRef}>
        <PanelSection title="Deck Assist">
          <PanelSectionRow>
            <div style={{ padding: "10px 4px", fontSize: 12, color: "#94A3B8" }}>Loading Deck Assist...</div>
          </PanelSectionRow>
        </PanelSection>
      </div>
    );
  }

  const updateSettings = (patch: PluginSettingsPatch, immediate: boolean = false) => {
    const prev = settingsRef.current || settings;
    if (!prev) return;
    const nextProfile = patch.account_profile
      ? { ...prev.account_profile, ...patch.account_profile }
      : prev.account_profile;
    const next: PluginSettingsData = {
      ...prev,
      ...patch,
      account_profile: nextProfile,
    };
    settingsRef.current = next;
    qamStore.cachedSettings = next;
    qamStore.settingsDirty = true;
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

  const activeAnswerProvider: AnswerProviderId = settings.active_answer_provider || "gemini";
  const providerStatus = settings.provider_status || {};
  const effectiveProviderId: AnswerProviderId =
    activeAnswerProvider !== "gemini" && providerStatus[activeAnswerProvider]?.has_key
      ? activeAnswerProvider
      : "gemini";
  const effectiveProviderLabel = PROVIDER_SPECS[effectiveProviderId]?.shortLabel || "Gemini";

  const handleSaveProviderKey = async (provider: AnswerProviderId, rawInput: string) => {
    const clean = rawInput.trim();
    if (!clean || keyBusy) return;
    const spec = PROVIDER_SPECS[provider];
    setKeyBusy(true);
    setKeyStatusMessage(null);
    try {
      const res = await saveAndVerifyProviderKey(provider, clean);
      if (res.ok) {
        setKeyInput("");
        setEditingKey(false);
        setWifiInfo(null);
        setKeyStatusMessage(`${spec.shortLabel} key verified and saved (${res.key_masked || "Active"}).`);
        recordFocusTarget("key-update");
        loadSettings();
        scheduleFocusRestore("key-update");
      } else {
        setKeyStatusMessage(res.error || `Failed to verify ${spec.label} API key.`);
      }
    } catch {
      setKeyStatusMessage("Unable to contact plugin backend.");
    } finally {
      setKeyBusy(false);
    }
  };

  const handleClearProviderKey = async (provider: AnswerProviderId) => {
    const spec = PROVIDER_SPECS[provider];
    setKeyBusy(true);
    setKeyStatusMessage(null);
    try {
      await clearProviderKey(provider);
      setKeyInput("");
      setEditingKey(false);
      setWifiInfo(null);
      setKeyStatusMessage(`Saved ${spec.shortLabel} API key removed.`);
      recordFocusTarget("key-wifi");
      loadSettings();
      scheduleFocusRestore("key-wifi");
    } finally {
      setKeyBusy(false);
    }
  };

  const handleToggleWifiReceiver = async (provider: AnswerProviderId) => {
    setKeyBusy(true);
    setKeyStatusMessage(null);
    try {
      if (wifiInfo?.active && (wifiInfo.provider || "gemini") === provider) {
        await stopWifiKeyReceiver();
        setWifiInfo(null);
        setKeyStatusMessage("Local Wi-Fi key receiver stopped.");
      } else {
        const res = await startWifiKeyReceiver(provider);
        if (res.ok && res.url && res.pin) {
          setWifiInfo({
            active: true,
            provider: res.provider || provider,
            url: res.url,
            pin: res.pin,
            qr_rows: res.qr_rows || [],
          });
        } else {
          setKeyStatusMessage(res.error || "Unable to start local Wi-Fi key receiver.");
        }
      }
    } catch {
      setKeyStatusMessage("Unable to contact plugin backend.");
    } finally {
      setKeyBusy(false);
    }
  };

  const handleSelectAnswerProvider = (nextProvider: AnswerProviderId) => {
    const segFocusId = `answer-provider-${nextProvider}`;
    recordFocusTarget(segFocusId);
    setKeyInput("");
    setEditingKey(false);
    setKeyStatusMessage(null);
    if (wifiInfo?.active && (wifiInfo.provider || "gemini") !== nextProvider) {
      void stopWifiKeyReceiver().catch(() => {});
      setWifiInfo(null);
    }
    updateSettings(
      { active_answer_provider: nextProvider, last_focused_id: segFocusId },
      true
    );
    scheduleFocusRestore(segFocusId);
  };

  const micSensitivity = Number(settings.mic_sensitivity ?? 75);
  const gateThreshold = calcGateThreshold(micSensitivity);

  return (
    <div
      ref={rootRef}
      onFocusCapture={(e: React.FocusEvent<HTMLDivElement>) => {
        const focusEl = (e.target as HTMLElement | null)?.closest?.("[data-assist-focus]");
        const focusId = focusEl?.getAttribute("data-assist-focus") || null;
        const prevId = lastFocusIdRef.current;
        recordFocusTarget(focusId);
        triggerSmartScroll(focusId, false, prevId);
      }}
      onPointerDownCapture={(e: React.PointerEvent<HTMLDivElement>) => {
        const focusEl = (e.target as HTMLElement | null)?.closest?.("[data-assist-focus]");
        const focusId = focusEl?.getAttribute("data-assist-focus") || null;
        recordFocusTarget(focusId);
      }}
    >
      <style>{QAM_PLUGIN_CSS}</style>

      <VoiceControlSection
        responseBoxRef={responseBoxRef}
        voiceState={voiceState}
        voiceBackend={voiceBackend}
        hasApiKey={hasGeminiKey}
        activeProviderLabel={effectiveProviderLabel}
        screenVisionEnabled={Boolean(settings.screen_vision_enabled ?? true)}
        activeGame={activeGame}
        micLevel={micLevel}
        gateThreshold={gateThreshold}
        speechDetected={speechDetected}
        liveTranscript={liveTranscript}
        pendingTranscript={pendingTranscript}
        thinkingStatus={thinkingStatus}
        responseTip={responseTip}
        responseError={responseError}
        responseFocused={responseFocused}
        resettingVoice={resettingVoice}
        canRetryLastVoice={canRetryLastVoice}
        onVoiceToggle={() => void handleVoiceToggle()}
        onResetVoice={() => void handleResetVoice()}
        onRetryLastVoice={() => void handleRetryLastVoice()}
        onResponseFocusChange={setResponseFocused}
        onRecordAndScrollFocus={() => {
          const prevId = lastFocusIdRef.current;
          recordFocusTarget("response-card");
          triggerSmartScroll("response-card", false, prevId);
        }}
        onStepReadingScroll={(dir) => stepResponseReadingScroll(rootRef.current, responseBoxRef.current, dir)}
        onActivateFallbackScroll={() =>
          smartScrollQamTarget(rootRef.current, "response-card", null, false, "voice-btn")
        }
      />

      <ApiKeySection
        hasGeminiKey={hasGeminiKey}
        geminiKeyMasked={settings.key_masked || providerStatus.gemini?.key_masked}
        activeAnswerProvider={activeAnswerProvider}
        providerStatus={providerStatus}
        editingKey={editingKey}
        keyInput={keyInput}
        keyBusy={keyBusy}
        statusMessage={keyStatusMessage}
        wifiInfo={wifiInfo}
        wifiCardRef={wifiCardRef}
        onSelectAnswerProvider={handleSelectAnswerProvider}
        onToggleEditingKey={() => setEditingKey((v) => !v)}
        onKeyInputChange={setKeyInput}
        onSaveKey={() => void handleSaveProviderKey(activeAnswerProvider, keyInput)}
        onClearKey={() => void handleClearProviderKey(activeAnswerProvider)}
        onToggleWifiReceiver={(provider) => void handleToggleWifiReceiver(provider)}
      />

      <PreferencesSection
        settings={settings}
        activeGame={activeGame}
        steamContextRef={steamContextRef}
        onUpdateSettings={updateSettings}
        onRecordFocus={(focusId) => recordFocusTarget(focusId)}
        onScheduleFocusRestore={(focusId) => scheduleFocusRestore(focusId)}
        onTriggerSmartScroll={(focusId, force) => triggerSmartScroll(focusId, force)}
      />

      <div style={{ height: 84 }} aria-hidden="true" />
    </div>
  );
}

export default definePlugin(() => {
  return {
    name: "Deck Assist",
    content: <QuickAccessSettings />,
    icon: <DeckAssistLogoSvg size={18} />,
  };
});
