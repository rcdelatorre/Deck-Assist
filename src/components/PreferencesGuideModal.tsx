import React, { useCallback, useEffect, useRef, useState } from "react";
import { DialogButton, Focusable, ModalRoot } from "@decky/ui";
import { SPOILER_OPTION_INFO, STYLE_OPTION_INFO } from "../types";

interface GuideCardButtonProps {
  className?: string;
  autoFocus?: boolean;
  "data-guide-key"?: string;
  "data-focused"?: "true" | "false";
  onFocus?: (e: React.FocusEvent<HTMLElement>) => void;
  onBlur?: () => void;
  onMouseEnter?: (e: React.MouseEvent<HTMLElement>) => void;
  onClick?: () => void;
  children?: React.ReactNode;
}

const GuideCardButton = DialogButton as unknown as React.ComponentType<GuideCardButtonProps>;

interface GuideCardProps {
  itemKey: string;
  title: string;
  detail: string;
  badgeText?: string;
  badgeActive: boolean;
  cardActive: boolean;
  focused: boolean;
  autoFocus?: boolean;
  scrollTopZero?: boolean;
  onFocusKey: (key: string, el: HTMLElement | null, scrollTopZero: boolean) => void;
  onBlurKey: (key: string) => void;
  onActivate: () => void;
}

function GuideCard({
  itemKey,
  title,
  detail,
  badgeText,
  badgeActive,
  cardActive,
  focused,
  autoFocus = false,
  scrollTopZero = false,
  onFocusKey,
  onBlurKey,
  onActivate,
}: GuideCardProps) {
  return (
    <GuideCardButton
      className={`da-guide-btn${cardActive ? " da-guide-btn-active" : ""}`}
      data-guide-key={itemKey}
      data-focused={focused ? "true" : "false"}
      autoFocus={autoFocus}
      onFocus={(e: React.FocusEvent<HTMLElement>) => onFocusKey(itemKey, e.currentTarget, scrollTopZero)}
      onBlur={() => onBlurKey(itemKey)}
      onMouseEnter={(e: React.MouseEvent<HTMLElement>) => onFocusKey(itemKey, e.currentTarget, scrollTopZero)}
      onClick={onActivate}
    >
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, marginBottom: 2 }}>
        <span style={{ fontWeight: 600, fontSize: 12.5, color: focused ? "#FFFFFF" : "#F8FAFC" }}>
          {title}
        </span>
        {badgeText && (
          <span style={{ fontSize: 10.5, fontWeight: 600, color: badgeActive ? "#7DD3FC" : "#94A3B8" }}>
            {badgeText}
          </span>
        )}
      </div>
      <div style={{ fontSize: 11, fontWeight: 400, color: focused ? "#E2E8F0" : "#CBD5E1", whiteSpace: "normal" }}>
        {detail}
      </div>
    </GuideCardButton>
  );
}

export interface PreferencesGuideModalProps {
  closeModal?: () => void;
  initialStyle: string;
  initialSpoiler: string;
  initialVision: boolean;
  initialSearch: boolean;
  onSelectStyle: (style: string) => void;
  onSelectSpoiler: (spoiler: string) => void;
  onToggleVision: (enabled: boolean) => void;
  onToggleSearch: (enabled: boolean) => void;
}

export function PreferencesGuideModal({
  closeModal,
  initialStyle,
  initialSpoiler,
  initialVision,
  initialSearch,
  onSelectStyle,
  onSelectSpoiler,
  onToggleVision,
  onToggleSearch,
}: PreferencesGuideModalProps) {
  const [selectedStyle, setSelectedStyle] = useState(initialStyle);
  const [selectedSpoiler, setSelectedSpoiler] = useState(initialSpoiler);
  const [visionEnabled, setVisionEnabled] = useState(initialVision);
  const [searchEnabled, setSearchEnabled] = useState(initialSearch);
  const [focusedKey, setFocusedKey] = useState<string>("style-0");
  const modalInnerRef = useRef<HTMLDivElement | null>(null);
  const scrollBoxRef = useRef<HTMLDivElement | null>(null);
  const lastCenteredKeyRef = useRef<string>("");
  const lastObservedElRef = useRef<HTMLElement | null>(null);

  const centerCardInView = useCallback((el: HTMLElement | null, key: string, scrollTopZero = false) => {
    const box = scrollBoxRef.current;
    if (!el || !box) return;
    if (lastCenteredKeyRef.current === key) return;
    lastCenteredKeyRef.current = key;
    const clampScroll = (top: number) => {
      try {
        box.scrollTo({ top, behavior: "smooth" });
      } catch {
        box.scrollTop = top;
      }
    };
    if (scrollTopZero) {
      clampScroll(0);
      return;
    }
    const boxRect = box.getBoundingClientRect();
    const elRect = el.getBoundingClientRect();
    const desiredTop = Math.max(6, (box.clientHeight - elRect.height) / 2);
    const nextTop = box.scrollTop + (elRect.top - boxRect.top - desiredTop);
    const maxTop = Math.max(0, box.scrollHeight - box.clientHeight);
    clampScroll(Math.max(0, Math.min(maxTop, nextTop)));
  }, []);

  useEffect(() => {
    const root = modalInnerRef.current;
    if (!root || typeof MutationObserver === "undefined") return;
    const syncGamepadFocus = () => {
      const gpTarget =
        root.querySelector<HTMLElement>(".da-guide-btn.gpfocus, .da-guide-done.gpfocus") ||
        root.querySelector<HTMLElement>(".da-guide-btn.gpfocuswithin, .da-guide-done.gpfocuswithin");
      if (!gpTarget || gpTarget === lastObservedElRef.current) return;
      lastObservedElRef.current = gpTarget;
      if (gpTarget.classList.contains("da-guide-done")) {
        setFocusedKey((cur) => (cur === "done" ? cur : "done"));
        return;
      }
      const key = gpTarget.getAttribute("data-guide-key") || "";
      if (key) {
        setFocusedKey((cur) => (cur === key ? cur : key));
        centerCardInView(gpTarget, key, key === "style-0");
      }
    };
    const obs = new MutationObserver(syncGamepadFocus);
    obs.observe(root, { attributes: true, attributeFilter: ["class"], subtree: true });
    return () => obs.disconnect();
  }, [centerCardInView]);

  const handleFocusKey = useCallback(
    (key: string, el: HTMLElement | null, scrollTopZero: boolean) => {
      setFocusedKey(key);
      centerCardInView(el, key, scrollTopZero);
    },
    [centerCardInView]
  );

  const handleBlurKey = useCallback((key: string) => {
    setFocusedKey((cur) => (cur === key ? "" : cur));
  }, []);

  return (
    <ModalRoot onCancel={closeModal} onEscKeypress={closeModal}>
      <style>{`
        .da-guide-btn {
          width: 100%;
          box-sizing: border-box;
          text-align: left;
          padding: 9px 11px !important;
          min-height: unset !important;
          height: auto !important;
          line-height: 1.38;
          border-radius: 7px !important;
          background: rgba(15, 23, 42, 0.88) !important;
          border: 1px solid rgba(148, 163, 184, 0.24) !important;
          box-shadow: none !important;
          transition: border-color 120ms ease, background-color 120ms ease, box-shadow 120ms ease;
        }

        .da-guide-btn.da-guide-btn-active {
          background: rgba(56, 189, 248, 0.12) !important;
          border-color: rgba(56, 189, 248, 0.45) !important;
        }

        .da-guide-btn:focus,
        .da-guide-btn.gpfocus,
        .da-guide-btn.gpfocuswithin,
        .da-guide-btn[data-focused="true"] {
          background: rgba(56, 189, 248, 0.25) !important;
          border: 2px solid #38BDF8 !important;
          box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.30), 0 6px 14px rgba(2, 132, 199, 0.25) !important;
          outline: none !important;
        }

        .da-guide-done {
          min-width: 112px;
          border-radius: 6px !important;
          border: 1px solid rgba(148, 163, 184, 0.28) !important;
          transition: border-color 120ms ease, box-shadow 120ms ease, background-color 120ms ease;
        }

        .da-guide-done:focus,
        .da-guide-done.gpfocus,
        .da-guide-done.gpfocuswithin,
        .da-guide-done[data-focused="true"] {
          background: rgba(56, 189, 248, 0.26) !important;
          border: 2px solid #38BDF8 !important;
          box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.30) !important;
          outline: none !important;
        }
      `}</style>

      <div ref={modalInnerRef} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <div style={{ fontSize: 16, fontWeight: 700, color: "#F8FAFC" }}>
          Style, Spoiler, Vision &amp; Web Guide
        </div>

        <div
          ref={scrollBoxRef}
          style={{
            maxHeight: "52vh",
            overflowY: "auto",
            padding: "6px 8px 16px 6px",
            display: "flex",
            flexDirection: "column",
            gap: 10,
          }}
        >
          <Focusable style={{ display: "flex", flexDirection: "column", gap: 7 }}>
            <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.06em", color: "#7DD3FC", marginBottom: 2 }}>
              Assistant Style
            </div>

            {STYLE_OPTION_INFO.map((opt, idx) => {
              const active = selectedStyle === opt.value;
              const itemKey = `style-${idx}`;

              return (
                <GuideCard
                  key={opt.value}
                  itemKey={itemKey}
                  title={opt.label}
                  detail={opt.detail}
                  badgeText={active ? "Active" : undefined}
                  badgeActive={active}
                  cardActive={active}
                  focused={focusedKey === itemKey}
                  autoFocus={idx === 0}
                  scrollTopZero={idx === 0}
                  onFocusKey={handleFocusKey}
                  onBlurKey={handleBlurKey}
                  onActivate={() => {
                    setFocusedKey(itemKey);
                    setSelectedStyle(opt.value);
                    onSelectStyle(opt.value);
                  }}
                />
              );
            })}

            <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.06em", color: "#7DD3FC", marginTop: 6, marginBottom: 2 }}>
              Spoiler Guard
            </div>
            {SPOILER_OPTION_INFO.map((opt, idx) => {
              const active = selectedSpoiler === opt.value;
              const itemKey = `spoiler-${idx}`;
              return (
                <GuideCard
                  key={opt.value}
                  itemKey={itemKey}
                  title={opt.label}
                  detail={opt.detail}
                  badgeText={active ? "Active" : undefined}
                  badgeActive={active}
                  cardActive={active}
                  focused={focusedKey === itemKey}
                  onFocusKey={handleFocusKey}
                  onBlurKey={handleBlurKey}
                  onActivate={() => {
                    setFocusedKey(itemKey);
                    setSelectedSpoiler(opt.value);
                    onSelectSpoiler(opt.value);
                  }}
                />
              );
            })}

            <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.06em", color: "#7DD3FC", marginTop: 6, marginBottom: 2 }}>
              Smart Screen Vision
            </div>
            <GuideCard
              itemKey="vision-0"
              title="Auto-Peek Only When Visual Context Is Needed"
              detail="To prevent the Quick Access Menu from covering the game or blurring Steam Library, Deck Assist listens to your question first. Only if visual context is needed, it briefly tucks the menu away to capture a clean frame and reopens right here."
              badgeText={visionEnabled ? "On" : "Off"}
              badgeActive={visionEnabled}
              cardActive={visionEnabled}
              focused={focusedKey === "vision-0"}
              onFocusKey={handleFocusKey}
              onBlurKey={handleBlurKey}
              onActivate={() => {
                setFocusedKey("vision-0");
                const next = !visionEnabled;
                setVisionEnabled(next);
                onToggleVision(next);
              }}
            />

            <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.06em", color: "#7DD3FC", marginTop: 6, marginBottom: 2 }}>
              Smart Web Search
            </div>
            <GuideCard
              itemKey="search-0"
              title="Auto-Lookup Only When Live Web Info Is Needed"
              detail="To keep normal gameplay questions fast, Deck Assist answers directly by default. Only when your question needs recent patches, prices, ProtonDB compatibility, or live/real-world facts does it pull fresh context from 100% free public Steam, ProtonDB, Wikipedia, and tech APIs."
              badgeText={searchEnabled ? "On" : "Off"}
              badgeActive={searchEnabled}
              cardActive={searchEnabled}
              focused={focusedKey === "search-0"}
              onFocusKey={handleFocusKey}
              onBlurKey={handleBlurKey}
              onActivate={() => {
                setFocusedKey("search-0");
                const next = !searchEnabled;
                setSearchEnabled(next);
                onToggleSearch(next);
              }}
            />
          </Focusable>
        </div>

        <Focusable style={{ display: "flex", justifyContent: "flex-end", paddingTop: 4 }}>
          <GuideCardButton
            className="da-guide-done"
            data-focused={focusedKey === "done" ? "true" : "false"}
            onFocus={() => setFocusedKey("done")}
            onBlur={() => setFocusedKey((cur) => (cur === "done" ? "" : cur))}
            onClick={closeModal}
          >
            Done
          </GuideCardButton>
        </Focusable>
      </div>
    </ModalRoot>
  );
}
