import React from "react";
import { DialogButton, PanelSectionRow } from "@decky/ui";
import type { ActiveGameInfo } from "../types";

export interface SteamContextCardProps {
  activeGame: ActiveGameInfo;
  steamContextRef: React.RefObject<HTMLDivElement | null>;
  onFocusAndScroll: () => void;
}

export function SteamContextCard({ activeGame, steamContextRef, onFocusAndScroll }: SteamContextCardProps) {
  const telemetryLine =
    [
      activeGame.deckVerified ? `Deck ${activeGame.deckVerified}` : "",
      activeGame.protonVersion || "",
      activeGame.richPresence || "",
      activeGame.performance?.fpsLimit ? `${activeGame.performance.fpsLimit} FPS` : "",
      typeof activeGame.performance?.batteryPct === "number" ? `${activeGame.performance.batteryPct}% bat` : "",
      typeof activeGame.performance?.apuTempC === "number" ? `${activeGame.performance.apuTempC}°C` : "",
    ]
      .filter(Boolean)
      .join(" · ") || "Monitoring active Steam session & hardware telemetry";

  return (
    <PanelSectionRow>
      <div
        ref={steamContextRef}
        data-assist-focus="steam-context"
        style={{ width: "100%", paddingTop: 14, marginTop: 4 }}
      >
        <DialogButton className="da-context-card" onClick={onFocusAndScroll}>
          <div style={{ color: "#E2E8F0", fontWeight: 600, fontSize: 10, lineHeight: 1.35, marginBottom: 2 }}>
            Detected Steam Context: {activeGame.title}
          </div>
          <div style={{ whiteSpace: "normal", fontSize: 9.5, lineHeight: 1.35, color: "#94A3B8" }}>
            {telemetryLine}
          </div>
        </DialogButton>
      </div>
    </PanelSectionRow>
  );
}
