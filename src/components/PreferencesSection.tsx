import React from "react";
import {
  ButtonItem,
  DialogButton,
  DropdownItem,
  Focusable,
  PanelSection,
  PanelSectionRow,
  SliderField,
  ToggleField,
  showModal,
} from "@decky/ui";
import {
  type ActiveGameInfo,
  type AssistantStyle,
  type PluginSettingsData,
  type PluginSettingsPatch,
  SPOILER_OPTION_INFO,
  STYLE_OPTION_INFO,
  type SpoilerPolicy,
} from "../types";
import { calcGateThreshold } from "../utils/audio";
import { PreferencesGuideModal } from "./PreferencesGuideModal";
import { SteamContextCard } from "./SteamContextCard";

const FlexPanelSection = PanelSection as React.ComponentType<{
  title?: React.ReactNode;
  children?: React.ReactNode;
}>;

export interface PreferencesSectionProps {
  settings: PluginSettingsData;
  activeGame: ActiveGameInfo;
  steamContextRef: React.Ref<HTMLDivElement>;
  onUpdateSettings: (patch: PluginSettingsPatch, immediate?: boolean) => void;
  onRecordFocus: (focusId: string) => void;
  onScheduleFocusRestore: (focusId: string) => void;
  onTriggerSmartScroll: (focusId: string, force?: boolean) => void;
}

export function PreferencesSection({
  settings,
  activeGame,
  steamContextRef,
  onUpdateSettings,
  onRecordFocus,
  onScheduleFocusRestore,
  onTriggerSmartScroll,
}: PreferencesSectionProps) {
  const micSensitivity = Number(settings.mic_sensitivity ?? 75);
  const gateThreshold = calcGateThreshold(micSensitivity);
  const activeStyleValue: AssistantStyle = settings.account_profile?.assistant_style || "concise";
  const activeSpoilerValue: SpoilerPolicy = settings.account_profile?.spoiler_policy || "balanced";
  const activeStyleMeta =
    STYLE_OPTION_INFO.find((opt) => opt.value === activeStyleValue) || STYLE_OPTION_INFO[0];
  const activeSpoilerMeta =
    SPOILER_OPTION_INFO.find((opt) => opt.value === activeSpoilerValue) || SPOILER_OPTION_INFO[1];

  return (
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
                onRecordFocus("prefs-info");
                showModal(
                  <PreferencesGuideModal
                    initialStyle={activeStyleValue}
                    initialSpoiler={activeSpoilerValue}
                    initialVision={Boolean(settings.screen_vision_enabled ?? true)}
                    initialSearch={Boolean(settings.search_grounding_enabled ?? true)}
                    onSelectStyle={(style) =>
                      onUpdateSettings(
                        { account_profile: { assistant_style: style as AssistantStyle }, last_focused_id: "prefs-info" },
                        true
                      )
                    }
                    onSelectSpoiler={(spoiler) =>
                      onUpdateSettings(
                        { account_profile: { spoiler_policy: spoiler as SpoilerPolicy }, last_focused_id: "prefs-info" },
                        true
                      )
                    }
                    onToggleVision={(enabled) =>
                      onUpdateSettings({ screen_vision_enabled: enabled, last_focused_id: "prefs-info" }, true)
                    }
                    onToggleSearch={(enabled) =>
                      onUpdateSettings({ search_grounding_enabled: enabled, last_focused_id: "prefs-info" }, true)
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
            onChange={(val: number) => {
              onRecordFocus("mic-sensitivity");
              onUpdateSettings({ mic_sensitivity: val, last_focused_id: "mic-sensitivity" }, false);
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
                onRecordFocus("mic-sensitivity");
                onUpdateSettings({ mic_sensitivity: 75, last_focused_id: "mic-sensitivity" }, true);
                onScheduleFocusRestore("mic-sensitivity");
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
            onChange={(opt: { data: AssistantStyle }) => {
              onRecordFocus("assistant-style");
              onUpdateSettings(
                { account_profile: { assistant_style: opt.data }, last_focused_id: "assistant-style" },
                true
              );
              onScheduleFocusRestore("assistant-style");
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
            onChange={(opt: { data: SpoilerPolicy }) => {
              onRecordFocus("spoiler-guard");
              onUpdateSettings(
                { account_profile: { spoiler_policy: opt.data }, last_focused_id: "spoiler-guard" },
                true
              );
              onScheduleFocusRestore("spoiler-guard");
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
            onChange={(val: boolean) => {
              onRecordFocus("screen-vision");
              onUpdateSettings(
                { screen_vision_enabled: Boolean(val), last_focused_id: "screen-vision" },
                true
              );
              onScheduleFocusRestore("screen-vision");
            }}
          />
        </div>
      </PanelSectionRow>

      <PanelSectionRow>
        <div data-assist-focus="web-search" style={{ width: "100%" }}>
          <ToggleField
            label="Smart Web Search"
            description="Auto-ground: searches the web only when your question needs live or recent info"
            checked={Boolean(settings.search_grounding_enabled ?? true)}
            onChange={(val: boolean) => {
              onRecordFocus("web-search");
              onUpdateSettings(
                { search_grounding_enabled: Boolean(val), last_focused_id: "web-search" },
                true
              );
              onScheduleFocusRestore("web-search");
            }}
          />
        </div>
      </PanelSectionRow>

      <SteamContextCard
        activeGame={activeGame}
        steamContextRef={steamContextRef}
        onFocusAndScroll={() => {
          onRecordFocus("steam-context");
          onTriggerSmartScroll("steam-context", true);
        }}
      />
    </FlexPanelSection>
  );
}
