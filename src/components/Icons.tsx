import React from "react";

export function DeckAssistLogoSvg({ size = 16 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="2.5" y="6.5" width="19" height="11" rx="4" stroke="currentColor" strokeWidth="1.9" />
      <rect x="7" y="9" width="10" height="6" rx="1.4" fill="currentColor" fillOpacity="0.22" stroke="currentColor" strokeWidth="1.4" />
      <path d="M5 10.6v2.8M3.6 12h2.8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      <circle cx="19" cy="10.8" r="0.95" fill="currentColor" />
      <circle cx="19" cy="13.4" r="0.95" fill="currentColor" />
      <path d="M9.6 13.1v-2.2M12 13.7v-3.4M14.4 12.8v-1.6" stroke="currentColor" strokeWidth="1.45" strokeLinecap="round" />
    </svg>
  );
}

export function QrCodeSvg({ rows, size = 138 }: { rows: string[]; size?: number }) {
  if (!rows || rows.length === 0) return null;
  const dim = rows.length;
  return (
    <svg
      width={size}
      height={size}
      viewBox={`0 0 ${dim} ${dim}`}
      shapeRendering="crispEdges"
      aria-label="Wi-Fi setup QR code"
    >
      <rect width={dim} height={dim} fill="#FFFFFF" />
      {rows.map((row, r) =>
        row.split("").map((cell, c) =>
          cell === "1" ? (
            <rect key={`${r}-${c}`} x={c} y={r} width={1} height={1} fill="#090D16" />
          ) : null
        )
      )}
    </svg>
  );
}
