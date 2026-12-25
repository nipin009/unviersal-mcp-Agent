import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";

export type VoiceState = "idle" | "starting" | "recording" | "transcribing";

/** Stops by itself a little before the API's limit (3 minutes). */
const MAX_SECONDS = 170;

let available: Promise<boolean> | null = null;
/** Whether the API takes recordings; asked once, and again after a failure. */
function speechAvailable(): Promise<boolean> {
  available ??= api.speech().then(
    (s) => s.enabled,
    () => {
      available = null;
      return false;
    },
  );
  return available;
}

function micError(e: unknown): string {
  const name = e instanceof DOMException ? e.name : "";
  if (name === "NotAllowedError") return "The microphone is blocked. Allow it for this site in your browser's settings.";
  if (name === "NotFoundError") return "No microphone was found.";
  return "The microphone can't be used right now.";
}

/** Record a voice message and turn it into text. `onText` gets the text and whether to send it. */
export function useVoice(onText: (text: string, send: boolean) => void) {
  const [enabled, setEnabled] = useState(false);
  const [state, setState] = useState<VoiceState>("idle");
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const outcome = useRef<"cancel" | "insert" | "send">("insert");
  const gone = useRef(false);
  const handler = useRef(onText);
  handler.current = onText;

  useEffect(() => {
    gone.current = false;
    // Browsers offer the microphone only on https and localhost.
    if (typeof MediaRecorder !== "undefined" && navigator.mediaDevices) {
      void speechAvailable().then((on) => !gone.current && setEnabled(on));
    }
    return () => {
      gone.current = true;
      outcome.current = "cancel";
      if (recorder.current?.state === "recording") recorder.current.stop();
    };
  }, []);

  const finish = useCallback((how: "cancel" | "insert" | "send") => {
    if (recorder.current?.state !== "recording") return;
    outcome.current = how;
    recorder.current.stop();
  }, []);

  useEffect(() => {
    if (state !== "recording") return;
    const began = Date.now();
    setSeconds(0);
    const timer = setInterval(() => {
      const s = Math.floor((Date.now() - began) / 1000);
      setSeconds(s);
      if (s >= MAX_SECONDS) finish("insert"); // cut off, so not sent unseen
    }, 250);
    // Anywhere on the page, before other Escape handlers (one of them stops the running reply).
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      finish("cancel");
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      clearInterval(timer);
      window.removeEventListener("keydown", onKey, true);
    };
  }, [state, finish]);

  const start = useCallback(async () => {
    setError(null);
    setState("starting");
    let mic: MediaStream;
    try {
      mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch (e) {
      if (!gone.current) {
        setError(micError(e));
        setState("idle");
      }
      return;
    }
    const release = () => mic.getTracks().forEach((t) => t.stop());
    if (gone.current) return release(); // left the chat while the browser was asking
    const chunks: Blob[] = [];
    const rec = new MediaRecorder(mic);
    recorder.current = rec;
    outcome.current = "insert";
    rec.ondataavailable = (e) => chunks.push(e.data);
    rec.onstop = async () => {
      release();
      const how = outcome.current;
      if (gone.current) return;
      if (how === "cancel") return setState("idle");
      setState("transcribing");
      try {
        const { text } = await api.transcribe(new Blob(chunks, { type: rec.mimeType }));
        if (gone.current) return;
        if (text) handler.current(text, how === "send");
        else setError("Nothing was heard. Try again, a little closer to the microphone.");
      } catch (e) {
        if (!gone.current) setError(`Voice message failed: ${e instanceof Error ? e.message : "try again"}`);
      } finally {
        if (!gone.current) setState("idle");
      }
    };
    rec.start();
    setState("recording");
  }, []);

  return { enabled, state, seconds, error, start, finish, clearError: () => setError(null) };
}
