import React, { useRef } from "react";
import { ButtonItem, Focusable, PanelSection, PanelSectionRow, TextField } from "@decky/ui";
import {
  ANSWER_PROVIDER_ORDER,
  type AnswerProviderId,
  PROVIDER_SPECS,
  type ProviderStatusEntry,
  type WifiInfo,
} from "../types";
import { QrCodeSvg } from "./Icons";

export interface ApiKeySectionProps {
  hasGeminiKey: boolean;
  geminiKeyMasked?: string;
  activeAnswerProvider: AnswerProviderId;
  providerStatus: Partial<Record<AnswerProviderId, ProviderStatusEntry>>;
  editingKey: boolean;
  keyInput: string;
  keyBusy: boolean;
  statusMessage: string | null;
  wifiInfo: WifiInfo | null;
  wifiCardRef: React.Ref<HTMLDivElement>;
  onSelectAnswerProvider: (provider: AnswerProviderId) => void;
  onToggleEditingKey: () => void;
  onKeyInputChange: (value: string) => void;
  onSaveKey: () => void;
  onClearKey: () => void;
  onToggleWifiReceiver: (provider: AnswerProviderId) => void;
}

function QrReceiverCard({
  wifiInfo,
  cardRef,
}: {
  wifiInfo: WifiInfo;
  cardRef: React.Ref<HTMLDivElement>;
}) {
  return (
    <PanelSectionRow>
      <div style={{ width: "100%", paddingTop: 12, paddingBottom: 12 }}>
        <div
          ref={cardRef}
          style={{
            width: "100%",
            boxSizing: "border-box",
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
      </div>
    </PanelSectionRow>
  );
}

export function ApiKeySection({
  hasGeminiKey,
  geminiKeyMasked,
  activeAnswerProvider,
  providerStatus,
  editingKey,
  keyInput,
  keyBusy,
  statusMessage,
  wifiInfo,
  wifiCardRef,
  onSelectAnswerProvider,
  onToggleEditingKey,
  onKeyInputChange,
  onSaveKey,
  onClearKey,
  onToggleWifiReceiver,
}: ApiKeySectionProps) {
  const lastActivatedRef = useRef<{ pid: AnswerProviderId; ts: number } | null>(null);
  const activateProvider = (pid: AnswerProviderId) => {
    const now = Date.now();
    if (lastActivatedRef.current && lastActivatedRef.current.pid === pid && now - lastActivatedRef.current.ts < 150) {
      return;
    }
    lastActivatedRef.current = { pid, ts: now };
    onSelectAnswerProvider(pid);
  };

  const isGeminiTab = activeAnswerProvider === "gemini";
  const activeSpec = PROVIDER_SPECS[activeAnswerProvider] || PROVIDER_SPECS.gemini;
  const activeStatus = providerStatus[activeAnswerProvider];
  const activeHasKey = isGeminiTab ? hasGeminiKey : Boolean(activeStatus?.has_key);
  const activeMasked = isGeminiTab
    ? geminiKeyMasked || activeStatus?.key_masked || "Configured"
    : activeStatus?.key_masked || "Configured";
  const showForm = !activeHasKey || editingKey;
  const isWifiForActive = Boolean(wifiInfo?.active && (wifiInfo.provider || "gemini") === activeAnswerProvider);

  const statusTone = isGeminiTab
    ? hasGeminiKey
      ? "ok"
      : "warn"
    : !hasGeminiKey || !activeHasKey
    ? "warn"
    : "info";

  const statusBg =
    statusTone === "ok"
      ? "rgba(6, 78, 59, 0.25)"
      : statusTone === "info"
      ? "rgba(12, 74, 110, 0.26)"
      : "rgba(120, 53, 15, 0.22)";
  const statusBorder =
    statusTone === "ok"
      ? "rgba(52, 211, 153, 0.30)"
      : statusTone === "info"
      ? "rgba(56, 189, 248, 0.32)"
      : "rgba(251, 191, 36, 0.30)";
  const statusColor =
    statusTone === "ok" ? "#6EE7B7" : statusTone === "info" ? "#E2E8F0" : "#FDE68A";

  const statusText = isGeminiTab
    ? hasGeminiKey
      ? `Gemini Active (${activeMasked}) · Powers Voice & Default Answers.`
      : "Required for Voice input & default answers — works out of the box once saved."
    : !hasGeminiKey
    ? "Voice input requires a Gemini key first — switch to Gemini above to add one (or save OpenRouter below)."
    : activeHasKey
    ? `OpenRouter Active (${activeMasked}) · Gemini handles Voice, OpenRouter answers.`
    : `Gemini handles Voice · Add a free OpenRouter key below to answer with ${activeSpec.modelDisplay}.`;

  return (
    <PanelSection title="AI Setup">
      <PanelSectionRow>
        <div style={{ width: "100%", paddingTop: 4, paddingBottom: 2 }}>
          <Focusable flow-children="horizontal" noFocusRing={true} className="da-provider-track" role="radiogroup" aria-label="AI Setup Provider">
            {ANSWER_PROVIDER_ORDER.map((pid) => {
              const spec = PROVIDER_SPECS[pid];
              const isSelected = activeAnswerProvider === pid;
              const ready = pid === "gemini" ? hasGeminiKey : Boolean(providerStatus[pid]?.has_key);
              const subLabel =
                pid === "gemini"
                  ? ready
                    ? "Required · Ready"
                    : "Required"
                  : ready
                  ? "Key saved"
                  : "Optional · Add";

              return (
                <Focusable
                  key={pid}
                  data-assist-focus={`answer-provider-${pid}`}
                  className={`da-provider-seg${isSelected ? " da-provider-seg-active" : ""}`}
                  focusClassName="gpfocus"
                  noFocusRing={true}
                  tabIndex={0}
                  role="radio"
                  aria-checked={isSelected}
                  onActivate={(evt: CustomEvent) => {
                    evt.preventDefault?.();
                    evt.stopPropagation?.();
                    activateProvider(pid);
                  }}
                  onClick={() => activateProvider(pid)}
                  onKeyDown={(e: React.KeyboardEvent<HTMLDivElement>) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      e.stopPropagation();
                      activateProvider(pid);
                    }
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: 5,
                      fontSize: 11.5,
                      fontWeight: 700,
                      lineHeight: 1.25,
                      color: isSelected ? "#F8FAFC" : "#CBD5E1",
                    }}
                  >
                    <span
                      style={{
                        width: 7,
                        height: 7,
                        borderRadius: "999px",
                        flexShrink: 0,
                        background: isSelected ? "#38BDF8" : "rgba(148, 163, 184, 0.35)",
                      }}
                    />
                    <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {spec.shortLabel}
                    </span>
                  </div>

                  <div
                    style={{
                      marginTop: 2,
                      paddingLeft: 12,
                      fontSize: 9.5,
                      lineHeight: 1.25,
                      color: isSelected ? "#7DD3FC" : "#94A3B8",
                      whiteSpace: "nowrap",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                    }}
                  >
                    {subLabel}
                  </div>
                </Focusable>
              );
            })}
          </Focusable>

          <div style={{ marginTop: 6, paddingLeft: 2, fontSize: 10, color: "#94A3B8", lineHeight: 1.35 }}>
            {activeSpec.modelDisplay} · {activeSpec.freeTierNote}
          </div>
        </div>
      </PanelSectionRow>

      <PanelSectionRow>
        <div
          style={{
            width: "100%",
            paddingTop: 10,
            paddingBottom: showForm && !activeHasKey ? 6 : 10,
          }}
        >
          <div
            style={{
              width: "100%",
              boxSizing: "border-box",
              padding: "9px 11px",
              borderRadius: 8,
              background: statusBg,
              border: `1px solid ${statusBorder}`,
              fontSize: 11,
              lineHeight: 1.45,
              fontWeight: 500,
              color: statusColor,
            }}
          >
            {statusText}
          </div>
        </div>
      </PanelSectionRow>

      {activeHasKey && (
        <>
          <PanelSectionRow>
            <div data-assist-focus="key-update" style={{ width: "100%" }}>
              <ButtonItem layout="below" onClick={onToggleEditingKey}>
                {editingKey ? "Cancel Update" : `Update ${activeSpec.shortLabel} Key`}
              </ButtonItem>
            </div>
          </PanelSectionRow>
          <PanelSectionRow>
            <div data-assist-focus="key-remove" style={{ width: "100%" }}>
              <ButtonItem layout="below" disabled={keyBusy} onClick={onClearKey}>
                {`Remove ${activeSpec.shortLabel} Key`}
              </ButtonItem>
            </div>
          </PanelSectionRow>
        </>
      )}

      {showForm && (
        <>
          <PanelSectionRow>
            <div
              style={{
                width: "100%",
                paddingTop: activeHasKey ? 12 : 4,
                paddingBottom: 10,
              }}
            >
              <div
                style={{
                  width: "100%",
                  boxSizing: "border-box",
                  padding: "9px 11px",
                  borderRadius: 8,
                  background: "rgba(15, 23, 42, 0.72)",
                  border: "1px solid rgba(148, 163, 184, 0.20)",
                  fontSize: 11,
                  lineHeight: 1.48,
                  color: "#E2E8F0",
                }}
              >
                <div>{activeSpec.setupInstructions}</div>
                <div style={{ marginTop: 5, fontSize: 10.5, color: "#7DD3FC" }}>
                  Setup link: {activeSpec.docsLabel}
                  {activeSpec.altDocsLabel ? ` · ${activeSpec.altDocsLabel}` : ""}
                </div>
              </div>
            </div>
          </PanelSectionRow>

          <PanelSectionRow>
            <div data-assist-focus="key-wifi" style={{ width: "100%" }}>
              <ButtonItem
                layout="below"
                disabled={keyBusy}
                onClick={() => onToggleWifiReceiver(activeAnswerProvider)}
              >
                {isWifiForActive ? "Stop Wi-Fi Setup" : "Wi-Fi Key Setup (QR)"}
              </ButtonItem>
            </div>
          </PanelSectionRow>

          {isWifiForActive && wifiInfo && <QrReceiverCard wifiInfo={wifiInfo} cardRef={wifiCardRef} />}

          <PanelSectionRow>
            <div data-assist-focus="key-input" style={{ width: "100%" }}>
              <TextField
                label={`${activeSpec.shortLabel} API Key`}
                bIsPassword={true}
                bShowClearAction={true}
                value={keyInput}
                placeholder={activeSpec.placeholder}
                onChange={(e: React.ChangeEvent<HTMLInputElement>) => onKeyInputChange(e.target.value)}
              />
            </div>
          </PanelSectionRow>

          <PanelSectionRow>
            <div data-assist-focus="key-save" style={{ width: "100%" }}>
              <ButtonItem
                layout="below"
                disabled={keyBusy || !keyInput.trim()}
                onClick={onSaveKey}
              >
                {keyBusy ? "Verifying..." : "Save & Verify Key"}
              </ButtonItem>
            </div>
          </PanelSectionRow>
        </>
      )}

      {statusMessage && (
        <PanelSectionRow>
          <div style={{ width: "100%", paddingTop: 12, paddingBottom: 10 }}>
            <div
              style={{
                width: "100%",
                boxSizing: "border-box",
                padding: "8px 10px",
                borderRadius: 8,
                background: "rgba(15, 23, 42, 0.72)",
                border: "1px solid rgba(148, 163, 184, 0.20)",
                fontSize: 11,
                lineHeight: 1.45,
                color: "#E2E8F0",
              }}
            >
              {statusMessage}
            </div>
          </div>
        </PanelSectionRow>
      )}
    </PanelSection>
  );
}
