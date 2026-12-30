import React from "react";
import { ButtonItem, PanelSection, PanelSectionRow } from "@decky/ui";
import { ResponseCard, type ResponseCardProps } from "./ResponseCard";

export interface VoiceControlSectionProps extends ResponseCardProps {
  resettingVoice: boolean;
  canRetryLastVoice: boolean;
  onVoiceToggle: () => void;
  onResetVoice: () => void;
  onRetryLastVoice: () => void;
}

export function VoiceControlSection({
  resettingVoice,
  canRetryLastVoice,
  onVoiceToggle,
  onResetVoice,
  onRetryLastVoice,
  ...responseProps
}: VoiceControlSectionProps) {
  const { voiceState, hasApiKey, responseError } = responseProps;

  return (
    <PanelSection title="Deck Assist">
      <PanelSectionRow>
        <div data-assist-focus="voice-btn" style={{ width: "100%" }}>
          <ButtonItem
            layout="below"
            disabled={!hasApiKey || voiceState === "thinking"}
            onClick={onVoiceToggle}
          >
            {voiceState === "recording"
              ? "Stop & Send"
              : voiceState === "thinking"
              ? "Thinking..."
              : "Ask Deck Assist by Voice"}
          </ButtonItem>
        </div>
      </PanelSectionRow>

      {voiceState === "recording" && (
        <PanelSectionRow>
          <div data-assist-focus="voice-reset" style={{ width: "100%" }}>
            <ButtonItem layout="below" disabled={resettingVoice} onClick={onResetVoice}>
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
              onClick={onRetryLastVoice}
            >
              Retry Last Question
            </ButtonItem>
          </div>
        </PanelSectionRow>
      )}

      {voiceState === "idle" && Boolean(responseError) && !canRetryLastVoice && (
        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              boxSizing: "border-box",
              fontSize: 11,
              lineHeight: 1.4,
              color: "#94A3B8",
              padding: "2px 4px 4px",
            }}
          >
            {hasApiKey
              ? "Press Ask Deck Assist by Voice to try again, or verify your key in AI Setup below."
              : "Add a Gemini Voice key in AI Setup below to start asking questions."}
          </div>
        </PanelSectionRow>
      )}

      <PanelSectionRow>
        <ResponseCard {...responseProps} />
      </PanelSectionRow>
    </PanelSection>
  );
}
