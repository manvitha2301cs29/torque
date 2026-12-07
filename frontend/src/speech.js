import { useRef, useState } from "react";

const MAX_RECORDING_MS = 15000;

// Microphone: the browser's own speech recognition where it exists (Chrome, Edge). Elsewhere (Firefox, many
// iPhones) record audio and let `upload(blob, lang)` send it to the server's Whisper. Tap again to stop.
// onText(text) gets browser results; onError(message) is called when voice can't be used.
export function useSpeech(lang, onText, { upload, onError } = {}) {
  const [listening, setListening] = useState(false);
  const recorder = useRef(null);

  const start = () => {
    // ?voice=whisper in the address forces the server's Whisper (to show it in Chrome or Edge)
    const forceServer = upload && new URLSearchParams(location.search).get("voice") === "whisper";
    const SR = !forceServer && (window.SpeechRecognition || window.webkitSpeechRecognition);
    if (SR) {
      const r = new SR();
      r.lang = lang === "hi" ? "hi-IN" : "en-IN";
      r.interimResults = false;
      r.onstart = () => setListening(true);
      r.onend = () => setListening(false);
      r.onerror = () => setListening(false);
      r.onresult = (e) => onText(e.results[0][0].transcript);
      r.start();
      return;
    }
    if (recorder.current) { recorder.current.stop(); return; }
    if (!upload || !window.MediaRecorder || !navigator.mediaDevices?.getUserMedia) { onError?.("unsupported"); return; }
    navigator.mediaDevices.getUserMedia({ audio: true }).then((stream) => {
      const r = new MediaRecorder(stream);
      const chunks = [];
      r.ondataavailable = (e) => e.data.size && chunks.push(e.data);
      r.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        recorder.current = null;
        setListening(false);
        upload(new Blob(chunks, { type: (r.mimeType || "audio/webm").split(";")[0] }), lang)
          .catch((e) => onError?.(e.status === 501 ? "no-server-voice" : e.message));
      };
      recorder.current = r;
      r.start();
      setListening(true);
      setTimeout(() => r.state === "recording" && r.stop(), MAX_RECORDING_MS);
    }).catch(() => onError?.("blocked"));
  };
  return [listening, start];
}
