import React, { useCallback, useEffect, useRef, useState } from "react";
import { definePlugin, useQuickAccessVisible } from "@decky/api";
import { PanelSection, PanelSectionRow } from "@decky/ui";
import {
  clearApiKey,
  detectActiveGame,
  getSettings,
  getWifiReceiverStatus,
  saveAndVerifyApiKey,
  saveSettings,
  startWifiKeyReceiver,
  stopWifiKeyReceiver,
} from "./api";
import { ApiKeySection } from "./components/ApiKeySection";
import { GeminiStarSvg } from "./components/Icons";
import { PreferencesSection } from "./components/PreferencesSection";
import { VoiceControlSection } from "./components/VoiceControlSection";
import { useQamFocusNavigation } from "./hooks/useQamFocusNavigation";
import { useVoiceAssistantActions } from "./hooks/useVoiceAssistantActions";
import { qamStore } from "./state/qamStore";
import type { ActiveGameInfo, PluginSettingsData, PluginSettingsPatch, WifiInfo } from "./types";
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
`;

function QuickAccessSettings() {
  const [settings, setSettings] = useState<PluginSettingsData | null>(qamStore.cachedSettings);
  const [activeGame, setActiveGame] = useState<ActiveGameInfo>(qamStore.activeGame);
  const [editingKey, setEditingKey] = useState(false);
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [keyBusy, setKeyBusy] = useState(false);
  const [keyMessage, setKeyMessage] = useState<string | null>(null);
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
  const hasApiKey = Boolean(settings?.has_api_key);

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
    } catch {}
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
    hasApiKey,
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
  }, [wifiInfo?.active]);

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
          setWifiInfo({ active: true, url: st.url, pin: st.pin, qr_rows: st.qr_rows || [] });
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
        hasApiKey={hasApiKey}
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
        hasApiKey={hasApiKey}
        keyMasked={settings.key_masked}
        editingKey={editingKey}
        apiKeyInput={apiKeyInput}
        keyBusy={keyBusy}
        keyMessage={keyMessage}
        wifiInfo={wifiInfo}
        wifiCardRef={wifiCardRef}
        onToggleEditing={() => setEditingKey((v) => !v)}
        onApiKeyInputChange={setApiKeyInput}
        onSaveApiKey={() => void handleSaveApiKey()}
        onClearApiKey={() => void handleClearApiKey()}
        onToggleWifiReceiver={() => void handleToggleWifiReceiver()}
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
    icon: <GeminiStarSvg size={18} />,
  };
});
