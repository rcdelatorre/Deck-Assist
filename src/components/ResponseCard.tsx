import React from "react";
import { Focusable } from "@decky/ui";
import type { ActiveGameInfo, TipData, VoiceState } from "../types";
import { formatTipBlocks } from "../utils/tipFormatting";
import { DeckAssistLogoSvg } from "./Icons";

export interface ResponseCardProps {
  responseBoxRef: React.Ref<HTMLDivElement>;
  voiceState: VoiceState;
  voiceBackend: string;
  hasApiKey: boolean;
  activeProviderLabel?: string;
  screenVisionEnabled: boolean;
  activeGame: ActiveGameInfo;
  micLevel: number;
  gateThreshold: number;
  speechDetected: boolean;
  liveTranscript: string;
  pendingTranscript: string;
  thinkingStatus: string;
  responseTip: TipData | null;
  responseError: string | null;
  responseFocused: boolean;
  onResponseFocusChange: (focused: boolean) => void;
  onRecordAndScrollFocus: () => void;
  onStepReadingScroll: (dir: -1 | 1) => boolean;
  onActivateFallbackScroll: () => void;
}

export function ResponseCard({
  responseBoxRef,
  voiceState,
  voiceBackend,
  hasApiKey,
  activeProviderLabel = "Gemini",
  screenVisionEnabled,
  activeGame,
  micLevel,
  gateThreshold,
  speechDetected,
  liveTranscript,
  pendingTranscript,
  thinkingStatus,
  responseTip,
  responseError,
  responseFocused,
  onResponseFocusChange,
  onRecordAndScrollFocus,
  onStepReadingScroll,
  onActivateFallbackScroll,
}: ResponseCardProps) {
  const containerBorder = responseError
    ? "1px solid rgba(251, 113, 133, 0.45)"
    : voiceState === "recording"
    ? "1px solid rgba(56, 189, 248, 0.65)"
    : voiceState === "thinking"
    ? "1px solid rgba(251, 191, 36, 0.55)"
    : responseTip
    ? "1px solid rgba(56, 189, 248, 0.30)"
    : "1px solid rgba(148, 163, 184, 0.20)";

  const providerSuffix = responseTip?.providerLabel ? ` · ${responseTip.providerLabel}` : "";
  const contextBannerText =
    responseTip && voiceState === "idle"
      ? responseTip.contextScope === "general"
        ? activeGame.is_game
          ? `General answer · Active game: ${responseTip.gameTitle || activeGame.title}${providerSuffix}${responseTip.usedVision ? " · Vision" : ""}${responseTip.usedSearch ? " · Web" : ""}`
          : `General answer · SteamOS Home${providerSuffix}${responseTip.usedVision ? " · Vision" : ""}${responseTip.usedSearch ? " · Web" : ""}`
        : `Context: ${responseTip.gameTitle || activeGame.title}${providerSuffix}${responseTip.usedVision ? " · Vision" : ""}${responseTip.usedSearch ? " · Web" : ""}`
      : activeGame.is_game
      ? `Game context: ${activeGame.title}${
          typeof activeGame.playtimeHours === "number" ? ` · ${activeGame.playtimeHours.toFixed(1)}h` : ""
        }${
          activeGame.achievementsTotal
            ? ` · ${activeGame.achievementsUnlocked ?? 0}/${activeGame.achievementsTotal} ach`
            : ""
        }${screenVisionEnabled ? " · Vision" : ""}`
      : `Context: SteamOS Home (General)${screenVisionEnabled ? " · Vision" : ""}`;

  return (
    <Focusable
      ref={responseBoxRef}
      data-assist-focus="response-card"
      className="da-response-card"
      focusClassName="gpfocus"
      noFocusRing={true}
      tabIndex={0}
      data-focused={responseFocused ? "true" : "false"}
      onFocus={() => onResponseFocusChange(true)}
      onBlur={() => onResponseFocusChange(false)}
      onGamepadFocus={() => {
        onResponseFocusChange(true);
        onRecordAndScrollFocus();
      }}
      onGamepadBlur={() => onResponseFocusChange(false)}
      onGamepadDirection={(evt: CustomEvent<{ button?: number }>) => {
        const btn = evt?.detail?.button;
        if (btn === 10 || btn === 9) {
          const dir: -1 | 1 = btn === 10 ? 1 : -1;
          if (onStepReadingScroll(dir)) {
            evt.preventDefault?.();
            evt.stopPropagation?.();
            return true as unknown as void;
          }
        }
        return false as unknown as void;
      }}
      onActivate={(evt: CustomEvent) => {
        if (onStepReadingScroll(1)) {
          evt.preventDefault?.();
          evt.stopPropagation?.();
        } else {
          onActivateFallbackScroll();
        }
      }}
      onKeyDown={(e: React.KeyboardEvent<HTMLDivElement>) => {
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          const dir: -1 | 1 = e.key === "ArrowDown" ? 1 : -1;
          if (onStepReadingScroll(dir)) {
            e.preventDefault();
            e.stopPropagation();
          }
        }
      }}
      style={{ border: containerBorder }}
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
            <DeckAssistLogoSvg size={14} />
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
        {contextBannerText}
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
                (pendingTranscript ? `Fetching ${activeProviderLabel} response...` : "Transcribing audio...")}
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

            {responseTip.fallbackNote && (
              <div
                style={{
                  background: "rgba(120, 53, 15, 0.34)",
                  border: "1px solid rgba(251, 191, 36, 0.40)",
                  borderRadius: 7,
                  padding: "6px 9px",
                  fontSize: 10.5,
                  fontWeight: 500,
                  lineHeight: 1.4,
                  color: "#FDE68A",
                }}
              >
                {responseTip.fallbackNote}
              </div>
            )}

            <div
              style={{
                display: "flex",
                flexDirection: "column",
                gap: 6,
                fontSize: 12.5,
                lineHeight: 1.52,
                color: "#F1F5F9",
              }}
            >
              {formatTipBlocks(responseTip.tip).map((block, idx) =>
                block.kind === "step" ? (
                  <div key={idx} style={{ display: "flex", alignItems: "flex-start", gap: 6 }}>
                    <span
                      style={{
                        color: "#7DD3FC",
                        fontWeight: 600,
                        minWidth: 17,
                        flexShrink: 0,
                        fontVariantNumeric: "tabular-nums",
                      }}
                    >
                      {block.marker}
                    </span>
                    <span style={{ flex: 1, minWidth: 0, overflowWrap: "anywhere" }}>{block.text}</span>
                  </div>
                ) : block.kind === "bullet" ? (
                  <div key={idx} style={{ display: "flex", alignItems: "flex-start", gap: 6 }}>
                    <span style={{ color: "#7DD3FC", fontWeight: 700, flexShrink: 0 }}>•</span>
                    <span style={{ flex: 1, minWidth: 0, overflowWrap: "anywhere" }}>{block.text}</span>
                  </div>
                ) : (
                  <div key={idx} style={{ overflowWrap: "anywhere" }}>
                    {block.text}
                  </div>
                )
              )}
            </div>

            {Array.isArray(responseTip.searchSources) && responseTip.searchSources.length > 0 && (
              <div style={{ fontSize: 10, lineHeight: 1.4, color: "#94A3B8" }}>
                Sources: {responseTip.searchSources.join(" · ")}
              </div>
            )}

            {responseTip.searchNote && (
              <div
                style={{
                  fontSize: 10,
                  lineHeight: 1.4,
                  color: "#FCD34D",
                  background: "rgba(120, 53, 15, 0.25)",
                  border: "1px solid rgba(251, 191, 36, 0.25)",
                  borderRadius: 6,
                  padding: "5px 8px",
                }}
              >
                {responseTip.searchNote}
              </div>
            )}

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
              ? `Your voice answers (${activeProviderLabel}) will appear here. Tap Ask Deck Assist by Voice above to start.`
              : "Add your required Gemini Voice key below to unlock Deck Assist."}
          </div>
        )}
      </div>
    </Focusable>
  );
}
