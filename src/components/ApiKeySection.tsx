import React from "react";
import { ButtonItem, PanelSection, PanelSectionRow, TextField } from "@decky/ui";
import type { WifiInfo } from "../types";
import { QrCodeSvg } from "./Icons";

export interface ApiKeySectionProps {
  hasApiKey: boolean;
  keyMasked?: string;
  editingKey: boolean;
  apiKeyInput: string;
  keyBusy: boolean;
  keyMessage: string | null;
  wifiInfo: WifiInfo | null;
  wifiCardRef: React.RefObject<HTMLDivElement | null>;
  onToggleEditing: () => void;
  onApiKeyInputChange: (value: string) => void;
  onSaveApiKey: () => void;
  onClearApiKey: () => void;
  onToggleWifiReceiver: () => void;
}

export function ApiKeySection({
  hasApiKey,
  keyMasked,
  editingKey,
  apiKeyInput,
  keyBusy,
  keyMessage,
  wifiInfo,
  wifiCardRef,
  onToggleEditing,
  onApiKeyInputChange,
  onSaveApiKey,
  onClearApiKey,
  onToggleWifiReceiver,
}: ApiKeySectionProps) {
  const showKeyForm = !hasApiKey || editingKey;

  return (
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
            ? `Gemini Key Active (${keyMasked || "Configured"})`
            : "Connect your free Gemini API key to activate"}
        </div>
      </PanelSectionRow>

      {hasApiKey && (
        <>
          <PanelSectionRow>
            <div data-assist-focus="key-update" style={{ width: "100%" }}>
              <ButtonItem layout="below" onClick={onToggleEditing}>
                {editingKey ? "Cancel Update" : "Update API Key"}
              </ButtonItem>
            </div>
          </PanelSectionRow>
          <PanelSectionRow>
            <div data-assist-focus="key-remove" style={{ width: "100%" }}>
              <ButtonItem layout="below" disabled={keyBusy} onClick={onClearApiKey}>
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
              Create your Gemini API key on a Phone, PC, or Desktop browser, then scan the QR code or type the local
              Wi-Fi URL below (Gaming Mode&apos;s built-in browser blocks Google AI Studio).
            </div>
          </PanelSectionRow>
          <PanelSectionRow>
            <div data-assist-focus="key-wifi" style={{ width: "100%" }}>
              <ButtonItem layout="below" disabled={keyBusy} onClick={onToggleWifiReceiver}>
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
                onChange={(e: React.ChangeEvent<HTMLInputElement>) => onApiKeyInputChange(e.target.value)}
              />
            </div>
          </PanelSectionRow>
          <PanelSectionRow>
            <div data-assist-focus="key-save" style={{ width: "100%" }}>
              <ButtonItem
                layout="below"
                disabled={keyBusy || !apiKeyInput.trim()}
                onClick={onSaveApiKey}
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
  );
}
