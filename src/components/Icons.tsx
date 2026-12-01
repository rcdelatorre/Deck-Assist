import React from "react";

export function GeminiStarSvg({ size = 16 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M12 2C12.7 7.1 16.9 11.3 22 12C16.9 12.7 12.7 16.9 12 22C11.3 16.9 7.1 12.7 2 12C7.1 11.3 11.3 7.1 12 2Z" />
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
