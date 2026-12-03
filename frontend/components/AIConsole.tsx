"use client";

import { FormEvent, KeyboardEvent, useEffect, useRef, useState } from "react";
import {
  Bot,
  Check,
  Copy,
  ExternalLink,
  LoaderCircle,
  Mic,
  Radio,
  Search,
  Send,
  Sparkles,
  Trash2,
  User,
  Volume2,
  VolumeX,
  Waves,
} from "lucide-react";
import GlassSelect from "./GlassSelect";
import { usePersistentAudio } from "./PersistentAudioProvider";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

type Props = { token: string; sessionId?: string; isListener?: boolean; canChangeVoice?: boolean };

type ChatMessage = {
  id: string | number;
  role: "user" | "assistant";
  content: string;
  created_at?: string;
  model?: string;
  external_listen_url?: string | null;
  missing_from_library?: boolean;
  resolved_song_title?: string | null;
};

type AIStatus = {
  mode: string;
  autopilot_enabled: boolean;
  pending_approvals: number;
};

type Discovery = {
  id: string;
  title: string;
  artist: string;
  duration_seconds: number;
  release_date: string | null;
};

type OnAirNews = {
  schedule_id: number;
  broadcast_at: string;
  duration_seconds: number;
  elapsed_seconds?: number;
  remaining_seconds?: number;
  bullets: string[];
};

type OnAirAnnouncement = {
  announcement_id: string;
  kind: string;
  text: string;
  duck_volume?: number;
  duration_seconds: number;
  elapsed_seconds?: number;
  remaining_seconds?: number;
};

type TTSStatus = {
  configured: boolean;
  provider: "elevenlabs" | "browser";
  model_id: string;
  has_default_voice: boolean;
  active_voice_id?: string;
};

const SYSTEM_VOICE_ID = "system";
const SARAH_VOICE_ID = "EXAVITQu4vr4xnSDxMaL";
const ALLOWED_VOICE_IDS = new Set([SYSTEM_VOICE_ID, SARAH_VOICE_ID]);

type ElevenVoice = {
  voice_id: string;
  name: string;
  category?: string;
};

type SpeechWindow = Window & {
  SpeechRecognition?: new () => SpeechRecognition;
  webkitSpeechRecognition?: new () => SpeechRecognition;
};

type SpeechRecognition = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  start: () => void;
  abort: () => void;
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal?: boolean }> }) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
};

const INITIAL_WELCOME_MESSAGE: ChatMessage = {
  id: "initial",
  role: "assistant",
  content:
    "Hello! I am NOVA, your live FM Radio Jockey co-host and universal AI assistant.\n\nI speak in clear English and Simple Hindi (सरल और आसान हिंदी). You can ask me anything, including radio show links, scripts, music playlists, science, coding, or any general question. How can I help you today?",
};

export default function AIConsole({ token, sessionId = "dashboard", isListener = false, canChangeVoice = false }: Props) {
  const [messages, setMessages] = useState<ChatMessage[]>([
    { ...INITIAL_WELCOME_MESSAGE, created_at: new Date().toISOString() },
  ]);
  const [inputPrompt, setInputPrompt] = useState("");
  const [status, setStatus] = useState<AIStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [copiedId, setCopiedId] = useState<string | number | null>(null);
  const [speakingId, setSpeakingId] = useState<string | number | null>(null);

  // Web Music Discovery
  const [search, setSearch] = useState("");
  const [results, setResults] = useState<Discovery[]>([]);
  const [searchLoading, setSearchLoading] = useState(false);

  // Voice Studio
  const [voiceActive, setVoiceActive] = useState(false);
  const [novaVoiceStatus, setNovaVoiceStatus] = useState("NOVA voice ready (English / Hindi)");
  const [lastHeard, setLastHeard] = useState("");
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [ttsStatus, setTtsStatus] = useState<TTSStatus | null>(null);
  const [selectedElevenVoiceId, setSelectedElevenVoiceId] = useState(SYSTEM_VOICE_ID);

  const chatContainerRef = useRef<HTMLDivElement | null>(null);
  const recognitionRef = useRef<SpeechRecognition | null>(null);
  const voiceActiveRef = useRef(false);
  const restartTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastCommandRef = useRef<{ text: string; at: number }>({ text: "", at: 0 });
  const heardBulletinsRef = useRef(new Set<string>());
  const pendingBulletinsRef = useRef(new Set<string>());
  const heardAnnouncementsRef = useRef(new Set<string>());
  const pendingAnnouncementsRef = useRef(new Set<string>());
  const speechDuckActiveRef = useRef(false);
  const speechDuckPercentRef = useRef(25);
  const { setSpeechDucking } = usePersistentAudio();
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioUrlRef = useRef<string | null>(null);
  const ttsAbortRef = useRef<AbortController | null>(null);
  const ttsRequestSeqRef = useRef(0);
  const ttsAudioCacheRef = useRef<Map<string, Blob>>(new Map());
  const selectedElevenVoiceRef = useRef(SYSTEM_VOICE_ID);
  const ttsConfiguredRef = useRef<boolean | null>(null);
  const ttsConfigReadyRef = useRef<Promise<void> | null>(null);

  // Load and cache browser voices reliably + sync station voice status
  useEffect(() => {
    if (typeof window === "undefined") return;

    const allowVoiceControl = canChangeVoice && !isListener;
    const rawSaved = allowVoiceControl ? (window.localStorage.getItem("nova_elevenlabs_voice_id") ?? "") : "";
    const savedVoice = ALLOWED_VOICE_IDS.has(rawSaved) ? rawSaved : SYSTEM_VOICE_ID;
    if (rawSaved && !ALLOWED_VOICE_IDS.has(rawSaved)) {
      window.localStorage.removeItem("nova_elevenlabs_voice_id");
    }
    selectedElevenVoiceRef.current = savedVoice;
    setSelectedElevenVoiceId(savedVoice);

    if (!("speechSynthesis" in window)) return;

    const updateVoices = () => {
      const vList = window.speechSynthesis.getVoices();
      if (vList && vList.length > 0) {
        setVoices(vList);
      }
    };

    updateVoices();
    window.speechSynthesis.onvoiceschanged = updateVoices;

    return () => {
      if ("speechSynthesis" in window) {
        window.speechSynthesis.onvoiceschanged = null;
      }
    };
  }, [canChangeVoice, isListener]);

  useEffect(() => {
    let active = true;
    const loadTtsConfig = async () => {
      try {
        const res = await fetch(`${API}/ai/tts/status`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (!res.ok || !active) return;
        const data: TTSStatus = await res.json();
        if (!active) return;
        ttsConfiguredRef.current = data.configured;
        setTtsStatus(data);

        const activeVoice =
          data.configured && data.active_voice_id === SARAH_VOICE_ID ? SARAH_VOICE_ID : SYSTEM_VOICE_ID;
        selectedElevenVoiceRef.current = activeVoice;
        setSelectedElevenVoiceId(activeVoice);
        setNovaVoiceStatus(
          activeVoice === SARAH_VOICE_ID
            ? "Sarah (ElevenLabs) voice ready (English / Hindi)"
            : "Default System Female voice ready (English / Hindi)"
        );
      } catch {
        // Fallback to Default System Voice silently if status endpoint is unreachable
      }
    };
    ttsConfigReadyRef.current = loadTtsConfig();
    const handleRefreshVoice = () => {
      ttsConfigReadyRef.current = loadTtsConfig();
    };
    window.addEventListener("station-refresh", handleRefreshVoice);
    return () => {
      active = false;
      window.removeEventListener("station-refresh", handleRefreshVoice);
    };
  }, [token, canChangeVoice, isListener]);

  const handleSelectElevenVoice = (voiceId: string) => {
    if (!canChangeVoice || isListener) return;
    const cleanVoice = voiceId === SARAH_VOICE_ID ? SARAH_VOICE_ID : SYSTEM_VOICE_ID;
    selectedElevenVoiceRef.current = cleanVoice;
    setSelectedElevenVoiceId(cleanVoice);
    setNovaVoiceStatus(
      cleanVoice === SARAH_VOICE_ID
        ? "Sarah (ElevenLabs) voice ready (English / Hindi)"
        : "Default System Female voice ready (English / Hindi)"
    );
    if (typeof window !== "undefined") {
      window.localStorage.setItem("nova_elevenlabs_voice_id", cleanVoice);
    }
    void fetch(`${API}/ai/tts/voice`, {
      method: "PUT",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ voice_id: cleanVoice }),
    }).catch(() => undefined);
  };

  // Auto-scroll to bottom of chat
  useEffect(() => {
    if (chatContainerRef.current) {
      chatContainerRef.current.scrollTo({
        top: chatContainerRef.current.scrollHeight,
        behavior: "smooth",
      });
    }
  }, [messages, loading]);

  // Load chat history from backend scoped to active account session
  useEffect(() => {
    let active = true;
    const fetchHistory = async () => {
      try {
        const res = await fetch(`${API}/ai/chat/history?session_id=${encodeURIComponent(sessionId)}`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (res.ok && active) {
          const data: ChatMessage[] = await res.json();
          if (data && data.length > 0) {
            setMessages(data);
          } else {
            setMessages([{ ...INITIAL_WELCOME_MESSAGE, created_at: new Date().toISOString() }]);
          }
        }
      } catch {
        // Non-blocking
      }
    };
    void fetchHistory();
    return () => {
      active = false;
    };
  }, [token, sessionId]);

  /**
   * Cleans and phonetically normalizes text for natural human-like speech.
   * - Expands acronyms (RJ -> R J, FM -> F M, AI -> A I) so they aren't spelled out weirdly.
   * - Strips all markdown markup (*, _, #, ~, `, >, |) so symbols aren't read.
   * - Strips stage directions ([Music in], (laughs)) and list markers (1., 2., •).
   * - Cleans hyphens and slashes so words are spoken smoothly.
   */
  const cleanForSpeech = (raw: string): string => {
    let text = raw;

    // Remove code blocks and inline code
    text = text.replace(/```[\s\S]*?```/g, " ");
    text = text.replace(/`([^`]+)`/g, "$1");

    // Remove stage directions, bracketed cues, parentheses notes: e.g. [Music In], (laughs), [0:30]
    text = text.replace(/\[[^\]]*\]/g, " ");
    text = text.replace(/\([^\)]*\)/g, " ");

    // Strip speaker headers and section markers
    text = text.replace(/^\s*(?:Host|RJ|Presenter|Announcer|RJ AI|RJ NOVA|NOVA|RJ Riya|Riya|User|Assistant|Note|Tip)\s*:\s*/gim, " ");
    text = text.replace(/^\s*(?:OPEN|LINK|AUDIENCE HOOK|OUTRO|INTRO|DELIVERY|CUE|SUMMARY|HEADLINES?)\s*:\s*/gim, " ");

    // Remove URLs and markdown links
    text = text.replace(/https?:\/\/\S+/gi, " ");
    text = text.replace(/\[([^\]]+)\]\([^)]+\)/g, "$1");

    // Remove emojis
    text = text.replace(
      /[\u{1F600}-\u{1F64F}\u{1F300}-\u{1F5FF}\u{1F680}-\u{1F6FF}\u{1F1E0}-\u{1F1FF}\u{2600}-\u{26FF}\u{2700}-\u{27BF}\u{1F900}-\u{1F9FF}\u{1FA70}-\u{1FAFF}]/gu,
      " "
    );

    // Phonetic expansions for acronyms and special symbols so they are pronounced naturally
    text = text.replace(/\bRadioPilot AI\b/gi, "Radio Pilot A I");
    text = text.replace(/\bRadioPilot\b/gi, "Radio Pilot");
    text = text.replace(/\bRJ\b/g, "R J");
    text = text.replace(/\bFM\b/g, "F M");
    text = text.replace(/\bAI\b/g, "A I");
    text = text.replace(/\bBPM\b/g, "B P M");
    text = text.replace(/\bBGM\b/g, "B G M");
    text = text.replace(/\bAM\b/g, "A M");
    text = text.replace(/\bPM\b/g, "P M");
    text = text.replace(/\bvs\.?\b/gi, "versus");
    text = text.replace(/\be\.g\.?,?\b/gi, "for example");
    text = text.replace(/\bi\.e\.?,?\b/gi, "that is");
    text = text.replace(/\bapprox\.?\b/gi, "approximately");
    text = text.replace(/&/g, " and ");
    text = text.replace(/%/g, " percent ");
    text = text.replace(/\+/g, " plus ");
    text = text.replace(/\//g, " or ");

    // Replace em/en dashes and hyphens between words (including Hindi words) so engine does not say "hyphen" or "dash"
    text = text.replace(/[—–―]+/g, ", ");
    text = text.replace(/([^\s])-+([^\s])/g, "$1 $2");

    // Strip markdown formatting symbols (*, _, #, ~, >, |, =, ^, @, $, \, {, }, <, >)
    text = text.replace(/[\*\_#\~>\|=\^@\$\\\{\}<>]/g, " ");

    // Strip list item markers (bullets, numbered lists like 1., 2.)
    text = text.replace(/^\s*[\d•\-*]\.?\s+/gm, " ");

    // Clean up punctuation repetitions and double quotes
    text = text.replace(/[""''`]/g, " ");
    text = text.replace(/([.!?]){2,}/g, "$1");
    text = text.replace(/\s+/g, " ");

    return text.trim();
  };

  /**
   * Strictly filters OUT all male voices.
   */
  const isMaleVoice = (voiceName: string): boolean => {
    const maleBlacklist = [
      "male", "man", "boy", "david", "mark", "george", "ravi", "hemant", "madhur", "pratham",
      "rohan", "aarav", "arjun", "rehaan", "kabir", "vikram", "guy", "stefan", "steffan",
      "pablo", "paul", "james", "richard", "clark", "steve", "michael", "daniel", "alok",
      "madhav", "prabhat", "anil", "ajay", "tarun", "deepak", "kunal", "rahul", "amit", "suresh",
      "roger", "charlie", "liam", "brian", "eric", "chris", "will", "adam", "bill", "andrew",
      "ryan", "tony", "jason", "davis", "callum", "harry", "christopher"
    ];
    const lower = voiceName.toLowerCase();
    return maleBlacklist.some((kw) => lower.includes(kw));
  };

  /**
   * Find the single best high-end female voice matching the text script type:
   * - If Devanagari text (हिंदी): Use Hindi female voice (Microsoft Swara, Heera, Google हिन्दी)
   * - If Latin text (English): Use Indian English female voice (Microsoft Neerja, Priya, Google Indian English)
   */
  const getFemaleNovaVoice = (isDevanagari: boolean): SpeechSynthesisVoice | null => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return null;
    const currentVoices = voices.length ? voices : window.speechSynthesis.getVoices();
    if (!currentVoices || currentVoices.length === 0) return null;

    // Filter out ANY male voice
    const femaleOnlyVoices = currentVoices.filter((v) => !isMaleVoice(v.name));

    if (isDevanagari) {
      // 1. Devanagari Hindi Text -> Prioritize Hindi (hi-IN) female voices
      const hindiPriorityNames = ["swara", "heera", "google हिन्दी", "kalpana", "ananya"];
      const hindiNamed = femaleOnlyVoices.find((v) => {
        const name = v.name.toLowerCase();
        const lang = v.lang.toLowerCase();
        return (lang.startsWith("hi") || name.includes("hindi")) && hindiPriorityNames.some((kw) => name.includes(kw));
      });
      if (hindiNamed) return hindiNamed;

      const anyHindiFemale = femaleOnlyVoices.find(
        (v) => v.lang.toLowerCase().startsWith("hi") || v.name.toLowerCase().includes("hindi")
      );
      if (anyHindiFemale) return anyHindiFemale;
    } else {
      // 2. English Text -> Prioritize Indian English (en-IN) female voices
      const indianEnglishNames = [
        "neerja", "priya", "google english (india)", "google india", "india english", "en-in", "en_in"
      ];
      const indianEnglishNamed = femaleOnlyVoices.find((v) => {
        const name = v.name.toLowerCase();
        const lang = v.lang.toLowerCase();
        const isEnIn = lang === "en-in" || lang === "en_in" || lang.includes("in");
        return (isEnIn || indianEnglishNames.some((kw) => name.includes(kw))) && !v.lang.toLowerCase().startsWith("hi");
      });
      if (indianEnglishNamed) return indianEnglishNamed;

      // Any en-IN voice in female list
      const anyEnIn = femaleOnlyVoices.find(
        (v) => (v.lang.toLowerCase() === "en-in" || v.lang.toLowerCase() === "en_in") && !v.lang.toLowerCase().startsWith("hi")
      );
      if (anyEnIn) return anyEnIn;
    }

    // 3. High quality natural global female voices (Aria, Jenny, Zira, Google English, Samantha)
    const naturalFemaleNames = ["aria", "jenny", "zira", "samantha", "victoria", "karen", "siri", "moira"];
    const naturalFemale = femaleOnlyVoices.find((v) => {
      const name = v.name.toLowerCase();
      return (
        naturalFemaleNames.some((kw) => name.includes(kw)) ||
        name.includes("female") ||
        (name.includes("google") && !name.includes("male"))
      );
    });
    if (naturalFemale) return naturalFemale;

    // 4. Any non-male fallback
    if (femaleOnlyVoices.length > 0) return femaleOnlyVoices[0];

    return null;
  };

  const cleanupAudioElement = () => {
    if (audioRef.current) {
      audioRef.current.onplay = null;
      audioRef.current.onended = null;
      audioRef.current.onerror = null;
      audioRef.current.pause();
      audioRef.current = null;
    }
    if (audioUrlRef.current) {
      URL.revokeObjectURL(audioUrlRef.current);
      audioUrlRef.current = null;
    }
  };

  const acquireSpeechDuck = (duckPercent = 25) => {
    speechDuckPercentRef.current = duckPercent;
    if (!speechDuckActiveRef.current) {
      speechDuckActiveRef.current = true;
      setSpeechDucking(true, duckPercent);
    }
  };

  const releaseSpeechDuck = () => {
    if (speechDuckActiveRef.current) {
      speechDuckActiveRef.current = false;
      setSpeechDucking(false);
    }
  };

  const stopActiveSpeech = () => {
    ttsRequestSeqRef.current += 1;
    if (ttsAbortRef.current) {
      ttsAbortRef.current.abort();
      ttsAbortRef.current = null;
    }
    cleanupAudioElement();
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    releaseSpeechDuck();
  };

  const readyVoiceLabel = () =>
    ttsConfiguredRef.current && selectedElevenVoiceRef.current === SARAH_VOICE_ID
      ? "Sarah (ElevenLabs) voice ready (English / Hindi)"
      : "Default System Female voice ready (English / Hindi)";

  const stopSpeaking = () => {
    stopActiveSpeech();
    setSpeakingId(null);
    setNovaVoiceStatus(readyVoiceLabel());
  };

  const speakWithBrowser = (
    id: string | number,
    spokenText: string,
    requestSeq: number,
    onStart?: () => void,
    onFailure?: () => void,
    onEnd?: () => void,
    statusLabel?: string
  ) => {
    if (requestSeq !== ttsRequestSeqRef.current) return;
    if (typeof window === "undefined" || !("speechSynthesis" in window)) {
      setSpeakingId(null);
      setNovaVoiceStatus("Speech synthesis not supported in this browser");
      onFailure?.();
      return;
    }

    window.speechSynthesis.cancel();

    const devanagariMatches = spokenText.match(/[\u0900-\u097F]/g);
    const isDevanagari = (devanagariMatches ? devanagariMatches.length : 0) > 6;
    const selectedVoice = getFemaleNovaVoice(isDevanagari);

    const utterance = new SpeechSynthesisUtterance(spokenText);
    if (selectedVoice) {
      utterance.voice = selectedVoice;
      utterance.lang = selectedVoice.lang;
    } else {
      utterance.lang = isDevanagari ? "hi-IN" : "en-IN";
    }

    utterance.rate = 1.06;
    utterance.pitch = 1.12;
    utterance.volume = 1.0;

    utterance.onstart = () => {
      if (requestSeq !== ttsRequestSeqRef.current) return;
      acquireSpeechDuck(speechDuckPercentRef.current);
      setSpeakingId(id);
      setNovaVoiceStatus(statusLabel || "NOVA is speaking on air (Default System Voice)...");
      onStart?.();
    };
    utterance.onend = () => {
      if (requestSeq !== ttsRequestSeqRef.current) return;
      releaseSpeechDuck();
      setSpeakingId(null);
      setNovaVoiceStatus(readyVoiceLabel());
      onEnd?.();
    };
    utterance.onerror = (event) => {
      if (requestSeq !== ttsRequestSeqRef.current) return;
      releaseSpeechDuck();
      if (event.error === "not-allowed") {
        setSpeakingId(null);
        setNovaVoiceStatus("Click anywhere to hear NOVA live...");
        const retryOnGesture = () => {
          window.removeEventListener("pointerdown", retryOnGesture);
          window.removeEventListener("keydown", retryOnGesture);
          if (requestSeq !== ttsRequestSeqRef.current) return;
          window.speechSynthesis.cancel();
          window.speechSynthesis.speak(utterance);
          window.speechSynthesis.resume();
        };
        window.addEventListener("pointerdown", retryOnGesture, { once: true });
        window.addEventListener("keydown", retryOnGesture, { once: true });
        return;
      }
      setSpeakingId(null);
      setNovaVoiceStatus("Voice playback failed");
      onFailure?.();
    };

    window.speechSynthesis.speak(utterance);
    window.speechSynthesis.resume();
  };

  /**
   * Speaks the message using the station voice (Default System Voice or ElevenLabs Sarah).
   * Optional seekOffsetSeconds resumes live Sarah broadcasts at the active server offset.
   */
  const speak = async (
    id: string | number,
    rawMessage: string,
    onStart?: () => void,
    onFailure?: () => void,
    onEnd?: () => void,
    seekOffsetSeconds = 0
  ) => {
    const spokenText = cleanForSpeech(rawMessage);
    if (!spokenText) {
      onEnd?.();
      return;
    }

    stopActiveSpeech();
    const requestSeq = ttsRequestSeqRef.current;

    const useSarah =
      selectedElevenVoiceRef.current === SARAH_VOICE_ID && ttsConfiguredRef.current !== false;
    if (!useSarah) {
      speakWithBrowser(id, spokenText, requestSeq, onStart, onFailure, onEnd);
      return;
    }

    const cacheKey = `${SARAH_VOICE_ID}::${spokenText}`;
    let audioBlob = ttsAudioCacheRef.current.get(cacheKey);

    try {
      if (!audioBlob) {
        setSpeakingId(id);
        setNovaVoiceStatus("Preparing Sarah voice...");
        const controller = new AbortController();
        ttsAbortRef.current = controller;

        const res = await fetch(`${API}/ai/tts`, {
          method: "POST",
          signal: controller.signal,
          headers: {
            Authorization: `Bearer ${token}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            text: spokenText,
            voice_id: canChangeVoice && !isListener ? SARAH_VOICE_ID : undefined,
          }),
        });

        if (ttsAbortRef.current === controller) {
          ttsAbortRef.current = null;
        }
        if (requestSeq !== ttsRequestSeqRef.current) return;

        if (!res.ok) {
          const errBody = await res.json().catch(() => null);
          const detail = errBody && typeof errBody.detail === "string" ? errBody.detail : `ElevenLabs HTTP ${res.status}`;
          throw new Error(detail);
        }
        audioBlob = await res.blob();
        if (!audioBlob.size) {
          throw new Error("Empty ElevenLabs audio response");
        }

        ttsAudioCacheRef.current.set(cacheKey, audioBlob);
        if (ttsAudioCacheRef.current.size > 24) {
          const oldestKey = ttsAudioCacheRef.current.keys().next().value;
          if (oldestKey) ttsAudioCacheRef.current.delete(oldestKey);
        }
      }

      if (requestSeq !== ttsRequestSeqRef.current) return;

      cleanupAudioElement();
      const objectUrl = URL.createObjectURL(audioBlob);
      const audio = new Audio(objectUrl);
      audioUrlRef.current = objectUrl;
      audioRef.current = audio;

      if (seekOffsetSeconds > 1.0) {
        await new Promise<void>((resolve) => {
          if (audio.readyState >= 1) {
            resolve();
            return;
          }
          const done = () => {
            audio.removeEventListener("loadedmetadata", done);
            audio.removeEventListener("error", done);
            resolve();
          };
          audio.addEventListener("loadedmetadata", done, { once: true });
          audio.addEventListener("error", done, { once: true });
        });
        if (requestSeq !== ttsRequestSeqRef.current) return;
        const audioDur = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : 0;
        if (audioDur > 0 && seekOffsetSeconds >= audioDur - 0.75) {
          cleanupAudioElement();
          setSpeakingId(null);
          setNovaVoiceStatus(readyVoiceLabel());
          onEnd?.();
          return;
        }
        if (audioDur > 0) {
          audio.currentTime = Math.min(seekOffsetSeconds, Math.max(0, audioDur - 0.75));
        }
      }

      audio.onplay = () => {
        if (requestSeq !== ttsRequestSeqRef.current) return;
        acquireSpeechDuck(speechDuckPercentRef.current);
        setSpeakingId(id);
        setNovaVoiceStatus("NOVA is speaking on air (Sarah)...");
        onStart?.();
      };
      audio.onended = () => {
        if (requestSeq !== ttsRequestSeqRef.current) return;
        releaseSpeechDuck();
        cleanupAudioElement();
        setSpeakingId(null);
        setNovaVoiceStatus(readyVoiceLabel());
        onEnd?.();
      };
      audio.onerror = () => {
        if (requestSeq !== ttsRequestSeqRef.current) return;
        releaseSpeechDuck();
        cleanupAudioElement();
        setSpeakingId(null);
        speakWithBrowser(id, spokenText, requestSeq, onStart, onFailure, onEnd, "Sarah unavailable · using Default System Voice...");
      };

      await audio.play();
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") {
        releaseSpeechDuck();
        return;
      }
      if (error instanceof DOMException && error.name === "NotAllowedError" && audioRef.current) {
        releaseSpeechDuck();
        const blockedAudio = audioRef.current;
        const startedAtMs = performance.now();
        setNovaVoiceStatus("Click anywhere to hear NOVA live...");
        const resumeOnGesture = () => {
          window.removeEventListener("pointerdown", resumeOnGesture);
          window.removeEventListener("keydown", resumeOnGesture);
          if (requestSeq !== ttsRequestSeqRef.current || audioRef.current !== blockedAudio) return;
          const extraSec = (performance.now() - startedAtMs) / 1000;
          const dur = Number.isFinite(blockedAudio.duration) && blockedAudio.duration > 0 ? blockedAudio.duration : 0;
          const targetTime = (seekOffsetSeconds || 0) + extraSec;
          if (dur > 0 && targetTime >= dur - 0.75) {
            cleanupAudioElement();
            setSpeakingId(null);
            setNovaVoiceStatus(readyVoiceLabel());
            onEnd?.();
            return;
          }
          if (dur > 0 && targetTime > 1.0) {
            blockedAudio.currentTime = Math.min(targetTime, Math.max(0, dur - 0.75));
          }
          void blockedAudio.play().catch(() => {
            cleanupAudioElement();
            onFailure?.();
          });
        };
        window.addEventListener("pointerdown", resumeOnGesture);
        window.addEventListener("keydown", resumeOnGesture);
        return;
      }
      if (requestSeq !== ttsRequestSeqRef.current) return;
      cleanupAudioElement();
      speakWithBrowser(id, spokenText, requestSeq, onStart, onFailure, onEnd, "Sarah unavailable · using Default System Voice...");
    }
  };

  const copyToClipboard = async (id: string | number, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      setTimeout(() => setCopiedId(null), 2000);
    } catch {
      // Fallback
    }
  };

  // Safe song playback detection
  const requestedSong = (text: string): string | null => {
    const spoken = text.trim();
    if (/^(what|why|how|who|where|when|can you|explain|tell me|is there|kya|kyun|kaise)\b/i.test(spoken)) {
      return null;
    }
    const match =
      spoken.match(/^(?:youtube\s+)?(?:please\s+)?(?:play|bajao|chalao)\s+(?:song\s+|gaana\s+)?(.+)/i) ||
      spoken.match(/^(.+?)\s+(?:chalao|bajao|baja do|chala do)$/i) ||
      spoken.match(/^(?:\u0915\u0943\u092a\u092f\u093e\s*)?(?:\u092f\u0942\u091f\u094d\u092f\u0942\u092c\s*(?:\u092a\u0930)?\s*)?(?:\u092a\u094d\u0932\u0947|\u091a\u0932\u093e\u0913|\u092c\u091c\u093e\u0913)\s*(?:\u0917\u093e\u0928\u093e\s*)?(.+)$/);

    const song = match?.[1]?.replace(/^(?:song|gaana|\u0917\u093e\u0928\u093e)\s+/i, "").trim();
    if (song && song.length >= 2 && !["music", "song", "gaana", "radio"].includes(song.toLowerCase())) {
      return song;
    }
    return null;
  };

  const openYouTube = async (song: string) => {
    try {
      const result = await fetch(`${API}/ai/youtube/play-url?q=${encodeURIComponent(song)}`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      const data = await result.json();
      if (!result.ok) throw new Error(data.detail ?? "YouTube search failed");
      window.open(data.url, "_blank");
    } catch {
      // Fallback
    }
  };

  // Send message to NOVA with full station control
  const sendMessage = async (promptToSend: string) => {
    const text = promptToSend.trim();
    if (!text || loading) return;

    const userMsg: ChatMessage = {
      id: Date.now(),
      role: "user",
      content: text,
      created_at: new Date().toISOString(),
    };

    setMessages((prev) => [...prev, userMsg]);
    setInputPrompt("");
    setLoading(true);

    try {
      const clientTz = Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Kolkata";
      const result = await fetch(`${API}/ai/chat`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({
          prompt: text,
          session_id: sessionId,
          mood: "balanced",
          duration_minutes: 60,
          metadata: {
            timezone: clientTz,
            timezone_offset_minutes: -new Date().getTimezoneOffset(),
            local_time: new Date().toISOString(),
          },
        }),
      });
      const data = await result.json();
      if (!result.ok) throw new Error(data.detail ?? "NOVA request failed");

      const replyContent = data.response ?? "No response received from NOVA.";
      const assistantMsg: ChatMessage = {
        id: Date.now() + 1,
        role: "assistant",
        content: replyContent,
        created_at: new Date().toISOString(),
        model: data.agent,
        external_listen_url: data.data?.external_listen_url ?? null,
        missing_from_library: Boolean(data.data?.missing_from_library),
        resolved_song_title: data.data?.resolved_song_title ?? null,
      };

      setMessages((prev) => [...prev, assistantMsg]);
      if (data.mode) setStatus(data);
      if (data.data?.forwarded_to_admin) {
        window.dispatchEvent(new Event("requests-refresh"));
      }
      // Immediately refresh station state, current playing track, volume, and playlists
      window.dispatchEvent(new Event("station-refresh"));
    } catch (error) {
      const errMsg: ChatMessage = {
        id: Date.now() + 1,
        role: "assistant",
        content: `Error: ${error instanceof Error ? error.message : "Failed to get response from NOVA."}`,
        created_at: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, errMsg]);
    } finally {
      setLoading(false);
    }
  };

  const handleClearHistory = async () => {
    if (!confirm("Are you sure you want to clear this conversation history?")) return;
    try {
      await fetch(`${API}/ai/chat/history?session_id=${encodeURIComponent(sessionId)}`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${token}` },
      });
      setMessages([
        {
          id: Date.now(),
          role: "assistant",
          content: "बातचीत का इतिहास साफ़ कर दिया गया है! NOVA आपके नए सवाल के लिए तैयार है!",
          created_at: new Date().toISOString(),
        },
      ]);
    } catch {
      // Ignore
    }
  };

  // Music search
  const findMusic = async (event: FormEvent) => {
    event.preventDefault();
    if (search.trim().length < 2) return;
    setSearchLoading(true);
    try {
      const result = await fetch(`${API}/ai/music/search?q=${encodeURIComponent(search)}`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      const data = await result.json();
      if (!result.ok) throw new Error(data.detail ?? "Search unavailable");
      setResults(data);
      if (Array.isArray(data) && data.length === 0) {
        setMessages((prev) => [
          ...prev,
          {
            id: Date.now(),
            role: "assistant",
            content: `Music Search: No results found for "${search}". Try searching with another song title or artist name.`,
            created_at: new Date().toISOString(),
          },
        ]);
      }
    } catch (error) {
      const errMsg: ChatMessage = {
        id: Date.now(),
        role: "assistant",
        content: `Music Search Error: ${error instanceof Error ? error.message : "Failed to search online music."}`,
        created_at: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, errMsg]);
    } finally {
      setSearchLoading(false);
    }
  };

  // Universal Voice Recognition (Listens to English and Hindi)
  const stopVoice = () => {
    voiceActiveRef.current = false;
    if (restartTimerRef.current) clearTimeout(restartTimerRef.current);
    recognitionRef.current?.abort();
    recognitionRef.current = null;
    setVoiceActive(false);
    setLastHeard("");
  };

  const startVoice = () => {
    const Speech = (window as SpeechWindow).SpeechRecognition || (window as SpeechWindow).webkitSpeechRecognition;
    if (!Speech) {
      alert("Voice speech recognition is supported in Google Chrome and Microsoft Edge.");
      return;
    }
    if (voiceActiveRef.current) {
      stopVoice();
      return;
    }
    const recognition = new Speech();
    recognitionRef.current = recognition;
    voiceActiveRef.current = true;
    setVoiceActive(true);
    recognition.lang = "hi-IN";
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.maxAlternatives = 6;

    recognition.onresult = (event) => {
      const result = event.results[event.results.length - 1];
      const alternatives = Array.from(result)
        .map((item) => item.transcript.trim())
        .filter(Boolean);
      const transcript = alternatives[0];
      if (!transcript) return;

      setLastHeard(transcript);
      if (!result.isFinal) return;

      const now = Date.now();
      if (lastCommandRef.current.text === transcript.toLowerCase() && now - lastCommandRef.current.at < 2500) {
        return;
      }
      lastCommandRef.current = { text: transcript.toLowerCase(), at: now };
      void sendMessage(transcript);
    };

    recognition.onerror = () => {
      if (voiceActiveRef.current) {
        setNovaVoiceStatus("Microphone access unavailable. Please grant microphone permission.");
      }
    };

    recognition.onend = () => {
      if (!voiceActiveRef.current) return;
      restartTimerRef.current = setTimeout(() => {
        try {
          recognition.start();
        } catch {
          // Already restarting
        }
      }, 350);
    };

    try {
      recognition.start();
      setNovaVoiceStatus("Listening to you in English / Hindi...");
    } catch {
      voiceActiveRef.current = false;
      setVoiceActive(false);
    }
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void sendMessage(inputPrompt);
    }
  };

  // Status and on-air news polling (active for BOTH Admin & Listeners, synced to live server offset)
  useEffect(() => {
    fetch(`${API}/ai/status`, { headers: { Authorization: `Bearer ${token}` } })
      .then((r) => (r.ok ? r.json() : null))
      .then(setStatus)
      .catch(() => undefined);

    const heardStorageKey = `nova_heard_bulletins_${sessionId || "default"}`;
    let activeBulletinKey: string | null = null;

    const loadPersistedHeard = (): string[] => {
      try {
        const raw = window.localStorage.getItem(heardStorageKey);
        const parsed = raw ? JSON.parse(raw) : [];
        return Array.isArray(parsed) ? parsed.map(String) : [];
      } catch {
        return [];
      }
    };

    const markBulletinHeard = (key: string) => {
      heardBulletinsRef.current.add(key);
      try {
        const current = loadPersistedHeard().filter((k) => k !== key);
        current.push(key);
        window.localStorage.setItem(heardStorageKey, JSON.stringify(current.slice(-20)));
      } catch {
        // Ignore storage errors
      }
    };

    const sliceBulletsFromElapsed = (bullets: string[], elapsedSec: number): string[] => {
      if (elapsedSec <= 2.0) return bullets;
      let cumulative = 0;
      const remaining: string[] = [];
      for (const bullet of bullets) {
        const cleaned = cleanForSpeech(bullet);
        const estimatedSec = Math.max(3.5, cleaned.length / 13.5);
        cumulative += estimatedSec;
        if (cumulative > elapsedSec + 0.5) {
          remaining.push(bullet);
        }
      }
      return remaining;
    };

    const checkScheduledNews = async () => {
      try {
        const result = await fetch(`${API}/ai/news/on-air`, { headers: { Authorization: `Bearer ${token}` } });
        if (!result.ok) return;
        const bulletin = (await result.json()) as OnAirNews | null;
        if (!bulletin || !bulletin.bullets.length) {
          if (activeBulletinKey !== null) {
            pendingBulletinsRef.current.delete(activeBulletinKey);
            activeBulletinKey = null;
            stopActiveSpeech();
          }
          return;
        }
        const bulletinKey = `${bulletin.schedule_id}-${bulletin.broadcast_at}`;
        if (
          heardBulletinsRef.current.has(bulletinKey) ||
          pendingBulletinsRef.current.has(bulletinKey) ||
          loadPersistedHeard().includes(bulletinKey)
        ) {
          return;
        }
        pendingBulletinsRef.current.add(bulletinKey);
        activeBulletinKey = bulletinKey;

        const announcement = `आज की ताज़ा ख़बरें:\n\n${bulletin.bullets.map((b, idx) => `${idx + 1}. ${b}`).join("\n")}`;
        const newsMsg: ChatMessage = {
          id: Date.now(),
          role: "assistant",
          content: announcement,
          created_at: new Date().toISOString(),
          model: "news-agent",
        };
        setMessages((prev) => [...prev, newsMsg]);

        let finished = false;
        const finishBulletin = () => {
          if (finished) return;
          finished = true;
          markBulletinHeard(bulletinKey);
          pendingBulletinsRef.current.delete(bulletinKey);
          if (activeBulletinKey === bulletinKey) {
            activeBulletinKey = null;
          }
          if (!isListener) {
            void fetch(`${API}/ai/news/completed`, {
              method: "POST",
              headers: {
                Authorization: `Bearer ${token}`,
                "Content-Type": "application/json",
              },
              body: JSON.stringify({ schedule_id: bulletin.schedule_id }),
            })
              .then(async (res) => {
                if (res.ok) {
                  const nextState = await res.json().catch(() => null);
                  if (nextState) {
                    window.dispatchEvent(new CustomEvent("station-state-update", { detail: nextState }));
                  }
                }
              })
              .finally(() => {
                window.dispatchEvent(new Event("station-refresh"));
              });
          } else {
            window.dispatchEvent(new Event("station-refresh"));
          }
        };

        if (ttsConfigReadyRef.current) {
          await ttsConfigReadyRef.current;
        }
        const elapsedSec = Math.max(0, Number(bulletin.elapsed_seconds ?? 0));
        const useSarah =
          selectedElevenVoiceRef.current === SARAH_VOICE_ID && ttsConfiguredRef.current !== false;

        if (useSarah) {
          void speak(newsMsg.id, announcement, undefined, finishBulletin, finishBulletin, elapsedSec);
        } else {
          const remainingBullets = sliceBulletsFromElapsed(bulletin.bullets, elapsedSec);
          if (!remainingBullets.length) {
            finishBulletin();
            return;
          }
          const prefix = elapsedSec <= 2.0 ? "आज की ताज़ा ख़बरें:\n\n" : "";
          const spokenSlice = `${prefix}${remainingBullets.map((b, idx) => `${idx + 1}. ${b}`).join("\n")}`;
          void speak(newsMsg.id, spokenSlice, undefined, finishBulletin, finishBulletin, 0);
        }
      } catch {
        // Best effort
      }
    };

    let activeAnnouncementId: string | null = null;

    const checkOnAirAnnouncement = async () => {
      try {
        const result = await fetch(`${API}/ai/announcement/on-air`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (!result.ok) return;
        const announcement = (await result.json()) as OnAirAnnouncement | null;
        if (!announcement || !announcement.text?.trim()) {
          if (activeAnnouncementId !== null) {
            pendingAnnouncementsRef.current.delete(activeAnnouncementId);
            activeAnnouncementId = null;
          }
          return;
        }
        const key = announcement.announcement_id;
        if (heardAnnouncementsRef.current.has(key) || pendingAnnouncementsRef.current.has(key)) {
          return;
        }
        pendingAnnouncementsRef.current.add(key);
        activeAnnouncementId = key;

        const msgId = Date.now() + 7;
        setMessages((prev) => {
          const last = prev[prev.length - 1];
          if (last && last.role === "assistant" && last.content.trim() === announcement.text.trim()) {
            return prev;
          }
          return [
            ...prev,
            {
              id: msgId,
              role: "assistant",
              content: announcement.text,
              created_at: new Date().toISOString(),
              model: `nova-${announcement.kind}`,
            },
          ];
        });

        let done = false;
        const finishAnnouncement = () => {
          if (done) return;
          done = true;
          heardAnnouncementsRef.current.add(key);
          pendingAnnouncementsRef.current.delete(key);
          if (activeAnnouncementId === key) {
            activeAnnouncementId = null;
          }
          releaseSpeechDuck();
          if (!isListener) {
            void fetch(`${API}/ai/announcement/completed`, {
              method: "POST",
              headers: { Authorization: `Bearer ${token}` },
            })
              .then(async (res) => {
                if (res.ok) {
                  const nextState = await res.json().catch(() => null);
                  if (nextState) {
                    window.dispatchEvent(new CustomEvent("station-state-update", { detail: nextState }));
                  }
                }
              })
              .finally(() => {
                window.dispatchEvent(new Event("station-refresh"));
              });
          } else {
            window.dispatchEvent(new Event("station-refresh"));
          }
        };

        if (ttsConfigReadyRef.current) {
          await ttsConfigReadyRef.current;
        }
        speechDuckPercentRef.current = announcement.duck_volume ?? 25;
        acquireSpeechDuck(speechDuckPercentRef.current);
        const elapsedSec = Math.max(0, Number(announcement.elapsed_seconds ?? 0));
        void speak(msgId, announcement.text, undefined, finishAnnouncement, finishAnnouncement, elapsedSec);
      } catch {
        // Best effort
      }
    };

    const handleStationRefresh = () => {
      void checkScheduledNews();
      void checkOnAirAnnouncement();
    };
    void checkScheduledNews();
    void checkOnAirAnnouncement();
    window.addEventListener("station-refresh", handleStationRefresh);
    const scheduledNewsTimer = window.setInterval(() => {
      void checkScheduledNews();
      void checkOnAirAnnouncement();
    }, 2500);

    return () => {
      voiceActiveRef.current = false;
      if (restartTimerRef.current) clearTimeout(restartTimerRef.current);
      recognitionRef.current?.abort();
      if (activeBulletinKey) {
        pendingBulletinsRef.current.delete(activeBulletinKey);
      }
      if (activeAnnouncementId) {
        pendingAnnouncementsRef.current.delete(activeAnnouncementId);
      }
      stopActiveSpeech();
      window.removeEventListener("station-refresh", handleStationRefresh);
      window.clearInterval(scheduledNewsTimer);
    };
  }, [token, isListener, sessionId]);

  // Markdown renderer component
  const renderFormattedContent = (content: string) => {
    const parts = content.split(/(```[\s\S]*?```)/g);
    return parts.map((part, index) => {
      if (part.startsWith("```") && part.endsWith("```")) {
        const firstLineBreak = part.indexOf("\n");
        const lang = firstLineBreak > 3 ? part.slice(3, firstLineBreak).trim() : "code";
        const codeText = firstLineBreak > 0 ? part.slice(firstLineBreak + 1, -3) : part.slice(3, -3);
        return (
          <div key={index} className="my-2 overflow-hidden rounded-lg border border-white/10 bg-slate-950/60 backdrop-blur-md">
            <div className="flex items-center justify-between border-b border-white/5 bg-white/5 px-3 py-1.5 text-xs text-slate-400">
              <span className="font-mono text-[#00CEC8]">{lang || "code"}</span>
              <button
                onClick={() => copyToClipboard(`code-${index}`, codeText)}
                className="flex items-center gap-1 text-slate-300 hover:text-white"
              >
                {copiedId === `code-${index}` ? <Check size={12} className="text-[#00CEC8]" /> : <Copy size={12} />}
                <span className="text-[10px]">{copiedId === `code-${index}` ? "Copied" : "Copy"}</span>
              </button>
            </div>
            <pre className="overflow-x-auto p-3 font-mono text-xs text-[#00CEC8]">{codeText}</pre>
          </div>
        );
      }

      const lines = part.split("\n");
      return (
        <div key={index} className="space-y-1.5">
          {lines.map((line, lIdx) => {
            if (!line.trim()) return <div key={lIdx} className="h-1" />;

            if (line.startsWith("### ")) {
              return (
                <h4 key={lIdx} className="mt-2 text-sm font-bold text-[#FF9C5F]">
                  {formatInline(line.slice(4))}
                </h4>
              );
            }
            if (line.startsWith("## ")) {
              return (
                <h3 key={lIdx} className="mt-3 text-base font-bold text-[#00CEC8]">
                  {formatInline(line.slice(3))}
                </h3>
              );
            }
            if (line.startsWith("# ")) {
              return (
                <h2 key={lIdx} className="mt-3 text-lg font-extrabold text-white">
                  {formatInline(line.slice(2))}
                </h2>
              );
            }

            if (line.match(/^[\*\-•]\s+/)) {
              return (
                <div key={lIdx} className="flex items-start gap-2 pl-1 text-slate-200">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#00CEC8]" />
                  <span className="flex-1">{formatInline(line.replace(/^[\*\-•]\s+/, ""))}</span>
                </div>
              );
            }

            const numMatch = line.match(/^(\d+)\.\s+(.*)/);
            if (numMatch) {
              return (
                <div key={lIdx} className="flex items-start gap-2 pl-1 text-slate-200">
                  <span className="shrink-0 font-bold text-[#00CEC8]">{numMatch[1]}.</span>
                  <span className="flex-1">{formatInline(numMatch[2])}</span>
                </div>
              );
            }

            if (line.startsWith("> ")) {
              return (
                <blockquote
                  key={lIdx}
                  className="my-1 border-l-2 border-[#00CEC8] bg-[#00CEC8]/10 py-1 pl-3 text-xs italic text-slate-300"
                >
                  {formatInline(line.slice(2))}
                </blockquote>
              );
            }

            return (
              <p key={lIdx} className="text-slate-200">
                {formatInline(line)}
              </p>
            );
          })}
        </div>
      );
    });
  };

  const formatInline = (text: string) => {
    const tokens = text.split(/(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)/g);
    return tokens.map((token, idx) => {
      if (token.startsWith("`") && token.endsWith("`")) {
        return (
          <code key={idx} className="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-xs text-[#FCEFC3]">
            {token.slice(1, -1)}
          </code>
        );
      }
      if (token.startsWith("**") && token.endsWith("**")) {
        return (
          <strong key={idx} className="font-semibold text-white">
            {token.slice(2, -2)}
          </strong>
        );
      }
      if (token.startsWith("*") && token.endsWith("*")) {
        return (
          <em key={idx} className="italic text-slate-300">
            {token.slice(1, -1)}
          </em>
        );
      }
      return token;
    });
  };

  return (
    <section className="panel flex flex-col overflow-hidden">
      {/* Clean Studio Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 bg-white/5 p-4 backdrop-blur-md">
        <div className="flex items-center gap-3">
          <div className="relative">
            <div className="grid h-10 w-10 place-items-center rounded-2xl bg-[#00CEC8] text-[#032023] shadow-lg shadow-[#00CEC8]/25">
              <Sparkles size={20} />
            </div>
            <span className="absolute -bottom-0.5 -right-0.5 flex h-3 w-3">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#EB4203] opacity-75"></span>
              <span className="relative inline-flex h-3 w-3 rounded-full bg-[#EB4203]"></span>
            </span>
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-base font-bold text-white">NOVA · Live AI Studio</h2>
              <span className="badge-turquoise text-[10px] py-0.5 px-2">
                {ttsStatus?.configured && selectedElevenVoiceId === SARAH_VOICE_ID
                  ? "Sarah Female RJ Voice"
                  : "Default System Female Voice"}
              </span>
            </div>
            <p className="text-xs text-slate-400">
              Universal Co-host · English · सरल हिन्दी
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {canChangeVoice && !isListener && (
            <div className="w-[180px]" title="Select Female RJ Voice">
              <GlassSelect<string>
                value={selectedElevenVoiceId}
                onChange={handleSelectElevenVoice}
                size="sm"
                searchable={false}
                menuMinWidth={190}
                ariaLabel="Select Female RJ Voice"
                options={[
                  { value: SYSTEM_VOICE_ID, label: "Default System Voice" },
                  ...(ttsStatus?.configured
                    ? [{ value: SARAH_VOICE_ID, label: "Sarah" }]
                    : []),
                ]}
              />
            </div>
          )}
          {speakingId && (
            <button
              onClick={stopSpeaking}
              className="flex items-center gap-1 rounded-lg bg-rose-500/20 px-2.5 py-1 text-xs font-semibold text-rose-300 border border-rose-500/30 hover:bg-rose-500/30 transition"
              title="Stop speaking"
            >
              <VolumeX size={14} className="animate-pulse" /> Stop Voice
            </button>
          )}

          <button
            onClick={handleClearHistory}
            className="glass-capsule flex items-center gap-1 px-3 py-1 text-xs text-slate-300 hover:text-white transition"
            title="Clear chat session"
          >
            <Trash2 size={13} /> Clear Chat
          </button>

          <span
            className={
              status?.autopilot_enabled
                ? "badge-turquoise text-xs"
                : "badge-coral text-xs"
            }
          >
            {status?.mode ?? "MANUAL"}
          </span>
        </div>
      </div>

      {/* Chat Messages Stream */}
      <div
        ref={chatContainerRef}
        className="flex-1 space-y-4 overflow-y-auto p-4 max-h-[500px] min-h-[360px] bg-slate-950/20"
      >
        {messages.map((msg) => {
          const isUser = msg.role === "user";
          const isSpeaking = speakingId === msg.id;

          return (
            <div
              key={msg.id}
              className={`flex items-start gap-3 text-sm ${
                isUser ? "flex-row-reverse" : "flex-row"
              }`}
            >
              {/* Avatar */}
              <div
                className={`grid h-8 w-8 shrink-0 place-items-center rounded-xl text-xs font-bold shadow-md ${
                  isUser
                    ? "bg-white text-slate-950"
                    : "bg-[#00CEC8] text-[#032023] shadow-[#00CEC8]/20"
                }`}
              >
                {isUser ? <User size={15} /> : <Bot size={15} />}
              </div>

              {/* Message Bubble (Liquid Glass Droplet Bloom Animation matching Image 2) */}
              <div
                className={`group relative max-w-[85%] rounded-2xl p-4 transition-all ${
                  isUser
                    ? "liquid-chat-bubble-user bg-white/[0.12] text-white rounded-tr-none border border-white/25 backdrop-blur-2xl shadow-xl"
                    : "liquid-chat-bubble glass-subcard text-slate-100 rounded-tl-none border border-white/25"
                }`}
              >
                {/* Header info */}
                <div className="mb-1.5 flex items-center justify-between gap-3 text-[11px] opacity-75">
                  <span className="font-semibold text-[#00CEC8]">{isUser ? "You" : "NOVA"}</span>
                  {msg.created_at && (
                    <span>
                      {new Date(msg.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                    </span>
                  )}
                </div>

                {/* Content */}
                <div className="leading-relaxed text-sm">
                  {isUser ? <p className="whitespace-pre-wrap">{msg.content}</p> : renderFormattedContent(msg.content)}
                </div>

                {!isUser && (msg.external_listen_url || (msg.missing_from_library && msg.resolved_song_title)) && (
                  <div className="mt-3 flex flex-wrap items-center gap-2 rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2 text-xs">
                    {msg.missing_from_library && msg.resolved_song_title && (
                      <span className="inline-flex items-center gap-1 rounded-full border border-[#00CEC8]/40 bg-[#00CEC8]/15 px-2.5 py-0.5 text-[11px] font-semibold text-[#00CEC8]">
                        Queued Same Artist: {msg.resolved_song_title}
                      </span>
                    )}
                    {msg.external_listen_url && (
                      <a
                        href={msg.external_listen_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1.5 rounded-full border border-[#FF9C5F]/45 bg-[#FF9C5F]/15 px-3 py-1 text-[11px] font-semibold text-[#FF9C5F] transition hover:bg-[#FF9C5F]/25"
                        title="Personal listening link only (not broadcast on station air)"
                      >
                        <ExternalLink size={12} />
                        <span>Listen on YouTube (Personal)</span>
                      </a>
                    )}
                  </div>
                )}

                {/* Action Bar for AI replies */}
                {!isUser && (
                  <div className="mt-3 flex items-center justify-between border-t border-white/10 pt-2 text-xs text-slate-400">
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => copyToClipboard(msg.id, msg.content)}
                        className="flex items-center gap-1 rounded-md px-1.5 py-0.5 hover:bg-white/10 hover:text-slate-200 transition-colors"
                        title="Copy text"
                      >
                        {copiedId === msg.id ? (
                          <>
                            <Check size={12} className="text-[#00CEC8]" />
                            <span className="text-[10px] text-[#00CEC8]">Copied</span>
                          </>
                        ) : (
                          <>
                            <Copy size={12} />
                            <span className="text-[10px]">Copy</span>
                          </>
                        )}
                      </button>

                      <button
                        onClick={() => (isSpeaking ? stopSpeaking() : speak(msg.id, msg.content))}
                        className={`badge-coral text-[11px] px-2.5 py-1 ${
                          isSpeaking ? "animate-pulse" : ""
                        }`}
                        title={isSpeaking ? "Stop voice" : "Listen to NOVA in authentic female voice"}
                      >
                        {isSpeaking ? <VolumeX size={13} className="animate-pulse" /> : <Volume2 size={13} />}
                        <span>{isSpeaking ? "Speaking..." : "Listen Voice"}</span>
                      </button>
                    </div>

                    {msg.model && (
                      <span className="font-mono text-[10px] text-slate-500">
                        {msg.model.replace("groq/", "")}
                      </span>
                    )}
                  </div>
                )}
              </div>
            </div>
          );
        })}

        {/* Loading Bubble */}
        {loading && (
          <div className="flex items-start gap-3 animate-in fade-in duration-150">
            <div className="grid h-8 w-8 place-items-center rounded-xl bg-[#00CEC8] text-[#032023]">
              <Sparkles size={15} className="animate-spin" />
            </div>
            <div className="glass-subcard flex items-center gap-2 rounded-2xl rounded-tl-none p-4 text-xs text-slate-300">
              <LoaderCircle className="animate-spin text-[#00CEC8]" size={16} />
              <span className="font-medium">NOVA is thinking and preparing the broadcast answer...</span>
            </div>
          </div>
        )}
      </div>

      {/* Voice Status Listening Banner */}
      {voiceActive && (
        <div className="flex items-center justify-between border-t border-[#00CEC8]/30 bg-[#00CEC8]/10 backdrop-blur-md px-4 py-2.5 text-xs text-slate-200">
          <div className="flex items-center gap-2">
            <span className="relative flex h-2.5 w-2.5">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#EB4203] opacity-75"></span>
              <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-[#EB4203]"></span>
            </span>
            <span className="font-semibold text-white">NOVA is listening (English / Hindi):</span>
            <span className="italic text-[#00CEC8]">{lastHeard ? `“${lastHeard}”` : "Speak to NOVA in English or Hindi..."}</span>
          </div>
          <button
            onClick={stopVoice}
            className="rounded-lg bg-rose-500 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-rose-600 transition"
          >
            Turn Off Mic
          </button>
        </div>
      )}

      {/* Clean Modern Input Box */}
      <div className="border-t border-white/10 bg-white/5 backdrop-blur-md p-4 space-y-3">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void sendMessage(inputPrompt);
          }}
          className="relative flex items-end gap-2"
        >
          <div className="relative flex-1">
            <textarea
              value={inputPrompt}
              onChange={(e) => setInputPrompt(e.target.value)}
              onKeyDown={handleKeyDown}
              rows={2}
              placeholder="Ask NOVA anything in English or Hindi (सरल हिंदी)..."
              className="glass-input w-full resize-none p-3 pr-10 text-sm text-slate-100 placeholder-slate-500 focus:outline-none"
              aria-label="Message NOVA"
            />
          </div>

          <div className="flex items-center gap-1.5 pb-1">
            <button
              type="button"
              onClick={startVoice}
              className={`grid h-10 w-10 place-items-center rounded-xl transition-all ${
                voiceActive
                  ? "bg-rose-600 text-white shadow-lg shadow-rose-600/30 animate-pulse"
                  : "glass-subcard text-slate-300 hover:text-[#00CEC8]"
              }`}
              title={voiceActive ? "Stop microphone" : "Speak to NOVA in English or Hindi"}
            >
              <Mic size={18} />
            </button>

            <button
              type="submit"
              disabled={loading || !inputPrompt.trim()}
              className="grid h-10 w-10 place-items-center rounded-xl bg-[#00CEC8] hover:bg-[#00b5af] text-[#032023] font-bold shadow-lg shadow-[#00CEC8]/25 transition-all hover:scale-105 disabled:opacity-50 disabled:hover:scale-100"
              title="Send message to NOVA (Enter)"
            >
              {loading ? <LoaderCircle size={18} className="animate-spin" /> : <Send size={18} />}
            </button>
          </div>
        </form>

        {/* Live Audio Engine Status & Online Music Finder */}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-white/10">
          <div className="flex items-center gap-1.5 text-xs text-[#00CEC8] font-medium">
            <Waves size={13} className="text-[#00CEC8] animate-pulse" />
            <span>
              {isListener ? `${novaVoiceStatus} · Queries forwarded to Admin` : novaVoiceStatus}
            </span>
          </div>

          {!isListener && (
            <form onSubmit={findMusic} className="flex items-center gap-1.5">
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search online music..."
                className="glass-input py-1 pl-2.5 pr-2 text-xs text-slate-200 placeholder-slate-500 focus:outline-none w-44 md:w-56"
              />
              <button
                type="submit"
                disabled={searchLoading}
                className="rounded-lg bg-[#00CEC8] hover:bg-[#00b5af] px-3 py-1 text-xs font-bold text-[#032023] transition"
              >
                {searchLoading ? <LoaderCircle size={12} className="animate-spin" /> : <Search size={12} />}
                <span>Find</span>
              </button>
            </form>
          )}
        </div>

        {/* Music Search Results Accordion */}
        {!isListener && results.length > 0 && (
          <div className="max-h-36 space-y-1.5 overflow-y-auto rounded-xl border border-white/10 bg-slate-950/70 backdrop-blur-md p-2">
            <div className="flex items-center justify-between pb-1 text-[11px] font-semibold text-slate-400">
              <span>Music Results ({results.length})</span>
              <button onClick={() => setResults([])} className="text-slate-500 hover:text-slate-300">
                Close
              </button>
            </div>
            {results.map((item) => (
              <div
                key={item.id}
                className="glass-subcard flex items-center justify-between p-2 text-xs hover:border-[#00CEC8]/40 transition"
              >
                <div>
                  <b className="text-white">{item.title}</b> <span className="text-slate-400">— {item.artist}</span>
                </div>
                <button
                  onClick={() => void openYouTube(`${item.title} ${item.artist}`)}
                  className="badge-coral text-[11px] py-1 px-2.5 cursor-pointer"
                >
                  <Radio size={11} /> Play YouTube
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
