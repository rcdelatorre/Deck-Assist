import { useCallback, useRef } from "react";
import type { MutableRefObject } from "react";
import { pushWebLivePcm, startWebLiveStream, transcribeLivePreview } from "../api";
import type { PluginSettingsData, RecordingMode } from "../types";
import { calcGateThreshold, encodePcm16Base64, encodeWav16kBase64 } from "../utils/audio";

interface SpeechRecognitionAlternativeLike {
  transcript?: string;
}

interface SpeechRecognitionResultEventLike {
  results: ArrayLike<ArrayLike<SpeechRecognitionAlternativeLike>>;
}

interface SpeechRecognitionLike {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((ev: SpeechRecognitionResultEventLike) => void) | null;
  onerror: (() => void) | null;
  start: () => void;
  stop: () => void;
}

type SpeechRecognitionConstructor = new () => SpeechRecognitionLike;

interface UseWebAudioCaptureParams {
  mountedRef: MutableRefObject<boolean>;
  recordingModeRef: MutableRefObject<RecordingMode>;
  settingsRef: MutableRefObject<PluginSettingsData | null>;
  liveTranscriptRef: MutableRefObject<string>;
  onLiveTranscript: (text: string) => void;
  onMicLevel: (level: number) => void;
  onSpeechDetected: (detected: boolean) => void;
}

export interface PackedWebAudioResult {
  base64: string;
  maxWindowLevel: number;
  peakLevel: number;
}

export function useWebAudioCapture({
  mountedRef,
  recordingModeRef,
  settingsRef,
  liveTranscriptRef,
  onLiveTranscript,
  onMicLevel,
  onSpeechDetected,
}: UseWebAudioCaptureParams) {
  const audioCtxRef = useRef<AudioContext | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const procRef = useRef<ScriptProcessorNode | null>(null);
  const gainRef = useRef<GainNode | null>(null);
  const chunksRef = useRef<Float32Array[]>([]);
  const chunkSamplesRef = useRef<number>(0);

  const webPreviewTimerRef = useRef<number | null>(null);
  const webPreviewBusyRef = useRef<boolean>(false);
  const webPreviewLastChunksRef = useRef<number>(0);
  const webSpeechRecRef = useRef<SpeechRecognitionLike | null>(null);
  const webPendingLiveChunksRef = useRef<Float32Array[]>([]);
  const webPendingLiveSamplesRef = useRef<number>(0);
  const webLiveChainRef = useRef<Promise<void>>(Promise.resolve());
  const webLiveStreamActiveRef = useRef<boolean>(false);
  const webWsConnectedRef = useRef<boolean>(false);
  const webLiveEpochRef = useRef<number>(0);

  const stopSpeechRecognition = useCallback(() => {
    const rec = webSpeechRecRef.current;
    if (!rec) return;
    rec.onresult = null;
    rec.onerror = null;
    try {
      rec.stop();
    } catch {
      // SpeechRecognition may already be stopped in CEF.
    }
    webSpeechRecRef.current = null;
  }, []);

  const attachWebSpeechRecognition = useCallback(() => {
    const win = window as unknown as {
      SpeechRecognition?: SpeechRecognitionConstructor;
      webkitSpeechRecognition?: SpeechRecognitionConstructor;
    };
    const SpeechRecCtor = win.SpeechRecognition || win.webkitSpeechRecognition;
    if (!SpeechRecCtor) return;
    try {
      const rec = new SpeechRecCtor();
      rec.continuous = true;
      rec.interimResults = true;
      rec.lang = "en-US";
      rec.onresult = (ev: SpeechRecognitionResultEventLike) => {
        if (recordingModeRef.current !== "web") return;
        let text = "";
        for (let i = 0; i < ev.results.length; i++) {
          text += (ev.results[i][0]?.transcript || "") + " ";
        }
        const clean = text.trim();
        if (clean) {
          liveTranscriptRef.current = clean;
          onLiveTranscript(clean);
        }
      };
      rec.onerror = () => {};
      rec.start();
      webSpeechRecRef.current = rec;
    } catch {
      // Optional Web Speech API unavailable or blocked in SteamOS CEF.
    }
  }, [liveTranscriptRef, onLiveTranscript, recordingModeRef]);

  const stopWebLiveHelpers = useCallback(() => {
    if (webPreviewTimerRef.current !== null) {
      window.clearInterval(webPreviewTimerRef.current);
      webPreviewTimerRef.current = null;
    }
    webPreviewBusyRef.current = false;
    webPreviewLastChunksRef.current = 0;
    webPendingLiveChunksRef.current = [];
    webPendingLiveSamplesRef.current = 0;
    webLiveStreamActiveRef.current = false;
    webWsConnectedRef.current = false;
    stopSpeechRecognition();
  }, [stopSpeechRecognition]);

  const cleanupWebAudio = useCallback(() => {
    if (procRef.current) {
      procRef.current.onaudioprocess = null;
      try {
        procRef.current.disconnect();
      } catch {
        // Node may already be disconnected during cleanup.
      }
      procRef.current = null;
    }
    if (gainRef.current) {
      try {
        gainRef.current.disconnect();
      } catch {
        // Node may already be disconnected during cleanup.
      }
      gainRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
    if (audioCtxRef.current) {
      audioCtxRef.current.close().catch(() => {});
      audioCtxRef.current = null;
    }
    chunksRef.current = [];
    chunkSamplesRef.current = 0;
  }, []);

  const disposeWebCapture = useCallback(() => {
    webLiveEpochRef.current += 1;
    stopWebLiveHelpers();
    cleanupWebAudio();
  }, [cleanupWebAudio, stopWebLiveHelpers]);

  const startWebCapture = useCallback(async (): Promise<boolean> => {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (!mountedRef.current) {
      stream.getTracks().forEach((track) => track.stop());
      return false;
    }
    const ctx = new AudioContext();
    const src = ctx.createMediaStreamSource(stream);
    const proc = ctx.createScriptProcessor(1024, 1, 1);
    const gain = ctx.createGain();
    gain.gain.value = 0;
    const sampleRateNow = ctx.sampleRate || 48000;
    const maxWebSamples = sampleRateNow * 25;
    const liveBatchSamples = Math.max(512, Math.floor(sampleRateNow * 0.085));

    webLiveEpochRef.current += 1;
    chunksRef.current = [];
    chunkSamplesRef.current = 0;
    webPreviewLastChunksRef.current = 0;
    webPendingLiveChunksRef.current = [];
    webPendingLiveSamplesRef.current = 0;
    webLiveChainRef.current = Promise.resolve();
    webLiveStreamActiveRef.current = false;
    webWsConnectedRef.current = false;

    proc.onaudioprocess = (event: AudioProcessingEvent) => {
      if (recordingModeRef.current !== "web" || !mountedRef.current) return;
      const batchEpoch = webLiveEpochRef.current;
      const input = event.inputBuffer.getChannelData(0);
      const copy = new Float32Array(input);
      chunksRef.current.push(copy);
      chunkSamplesRef.current += copy.length;
      while (chunkSamplesRef.current > maxWebSamples && chunksRef.current.length > 1) {
        const dropped = chunksRef.current.shift();
        if (dropped) chunkSamplesRef.current -= dropped.length;
      }
      let sq = 0;
      for (let i = 0; i < input.length; i++) sq += input[i] * input[i];
      const rms = Math.sqrt(sq / Math.max(1, input.length));
      const lvl = Math.min(100, Math.round(rms * 550));
      const activeSens = Number(settingsRef.current?.mic_sensitivity ?? 75);
      const activeGate = calcGateThreshold(activeSens);
      onMicLevel(lvl);
      if (lvl >= activeGate) onSpeechDetected(true);

      webPendingLiveChunksRef.current.push(copy);
      webPendingLiveSamplesRef.current += copy.length;
      if (webPendingLiveSamplesRef.current >= liveBatchSamples) {
        const batch = webPendingLiveChunksRef.current;
        webPendingLiveChunksRef.current = [];
        webPendingLiveSamplesRef.current = 0;
        const pcmB64 = encodePcm16Base64(batch, sampleRateNow);
        if (pcmB64) {
          webLiveChainRef.current = webLiveChainRef.current
            .then(() => {
              if (
                recordingModeRef.current !== "web" ||
                !mountedRef.current ||
                batchEpoch !== webLiveEpochRef.current
              ) {
                return;
              }
              return pushWebLivePcm(pcmB64).then((r) => {
                if (
                  recordingModeRef.current !== "web" ||
                  !mountedRef.current ||
                  batchEpoch !== webLiveEpochRef.current
                ) {
                  return;
                }
                if (typeof r?.ws_connected === "boolean") {
                  webWsConnectedRef.current = r.ws_connected;
                }
                const clean = (r?.live_transcript || "").trim();
                if (clean && clean !== liveTranscriptRef.current) {
                  liveTranscriptRef.current = clean;
                  onLiveTranscript(clean);
                }
              });
            })
            .catch(() => {});
        }
      }
    };

    src.connect(proc);
    proc.connect(gain);
    gain.connect(ctx.destination);
    streamRef.current = stream;
    audioCtxRef.current = ctx;
    procRef.current = proc;
    gainRef.current = gain;

    void startWebLiveStream()
      .then((r) => {
        if (mountedRef.current && recordingModeRef.current === "web") {
          webLiveStreamActiveRef.current = Boolean(r?.ok);
        }
      })
      .catch(() => {
        webLiveStreamActiveRef.current = false;
      });

    attachWebSpeechRecognition();

    webPreviewTimerRef.current = window.setInterval(() => {
      if (recordingModeRef.current !== "web" || webPreviewBusyRef.current || webWsConnectedRef.current) return;
      if (chunksRef.current.length < 16 || chunksRef.current.length < webPreviewLastChunksRef.current + 12) return;
      const previewEpoch = webLiveEpochRef.current;
      webPreviewLastChunksRef.current = chunksRef.current.length;
      webPreviewBusyRef.current = true;
      const rate = audioCtxRef.current?.sampleRate || 48000;
      const activeSens = Number(settingsRef.current?.mic_sensitivity ?? 75);
      const activeGate = calcGateThreshold(activeSens);
      const { base64, maxWindowLevel, peakLevel } = encodeWav16kBase64(chunksRef.current.slice(-300), rate, activeSens);
      const softFloor = Math.max(2, Math.floor(activeGate / 2));
      if (maxWindowLevel < softFloor && peakLevel < softFloor + 4) {
        webPreviewBusyRef.current = false;
        return;
      }
      transcribeLivePreview(base64, "audio/wav")
        .then((r) => {
          if (
            recordingModeRef.current !== "web" ||
            webWsConnectedRef.current ||
            previewEpoch !== webLiveEpochRef.current
          ) {
            return;
          }
          const clean = (r?.transcript || "").trim();
          if (clean) {
            liveTranscriptRef.current = clean;
            onLiveTranscript(clean);
          }
        })
        .catch(() => {})
        .finally(() => {
          if (previewEpoch === webLiveEpochRef.current) {
            webPreviewBusyRef.current = false;
          }
        });
    }, 320);

    return true;
  }, [
    attachWebSpeechRecognition,
    liveTranscriptRef,
    mountedRef,
    onLiveTranscript,
    onMicLevel,
    onSpeechDetected,
    recordingModeRef,
    settingsRef,
  ]);

  const resetWebCapture = useCallback(() => {
    webLiveEpochRef.current += 1;
    const resetEpoch = webLiveEpochRef.current;
    chunksRef.current = [];
    chunkSamplesRef.current = 0;
    webPreviewLastChunksRef.current = 0;
    webPreviewBusyRef.current = false;
    webPendingLiveChunksRef.current = [];
    webPendingLiveSamplesRef.current = 0;
    webLiveChainRef.current = Promise.resolve();
    webLiveStreamActiveRef.current = false;
    webWsConnectedRef.current = false;
    stopSpeechRecognition();
    webLiveChainRef.current = startWebLiveStream()
      .then((r) => {
        if (mountedRef.current && recordingModeRef.current === "web" && resetEpoch === webLiveEpochRef.current) {
          webLiveStreamActiveRef.current = Boolean(r?.ok);
        }
      })
      .catch(() => {
        if (resetEpoch === webLiveEpochRef.current) {
          webLiveStreamActiveRef.current = false;
        }
      });
    attachWebSpeechRecognition();
  }, [attachWebSpeechRecognition, mountedRef, recordingModeRef, stopSpeechRecognition]);

  const stopAndPackWebAudio = useCallback(
    (sensitivity: number): PackedWebAudioResult => {
      webLiveEpochRef.current += 1;
      stopWebLiveHelpers();
      const chunks = chunksRef.current.slice();
      const rate = audioCtxRef.current?.sampleRate || 48000;
      cleanupWebAudio();
      const { base64, maxWindowLevel, peakLevel } = encodeWav16kBase64(chunks, rate, sensitivity);
      return { base64, maxWindowLevel, peakLevel };
    },
    [cleanupWebAudio, stopWebLiveHelpers]
  );

  return {
    startWebCapture,
    resetWebCapture,
    stopAndPackWebAudio,
    disposeWebCapture,
  };
}
