"""Browser-side text-to-speech helper for Layer 3.

Uses the Web Speech API in the candidate's browser to "speak" the interview
question out loud. This is intentionally browser-side (no Azure call) so:

  1. We don't need a TTS deployment we don't currently have on Capgemini's
     Azure (only chat + transcribe are deployed in CAPSTONE_CONFIG).
  2. There's zero added latency, the browser starts speaking immediately.
  3. There's no API cost per question.

Tradeoff: voice quality depends on the candidate's OS/browser. Edge and
Chrome on Windows/Mac sound good. Safari is decent. Firefox can be flat.

If a `gpt-4o-mini-tts` deployment is ever added to Capstone Azure, swap
the implementation in `speak()` to call that endpoint and stream the
returned MP3, the public API of this module stays identical.
"""

from __future__ import annotations

import json
import uuid

import streamlit.components.v1 as components


def speak(text: str, *, autoplay: bool = True, voice_hint: str = "en") -> None:
    """Render a hidden HTML component that speaks `text` aloud once.

    A unique key per call ensures Streamlit re-mounts the component every
    rerun, which retriggers playback. Without this the same instance would
    be reused and the audio wouldn't replay.

    Voice selection is pinned to a known female voice across all browsers
    so the candidate hears the same voice for every question, every replay,
    and every re-record. We also wait for the voices list to actually
    populate before speaking; on some browsers (Chrome especially) voices
    load asynchronously and calling speak() immediately after mount gets
    the wrong default voice.

    Args:
        text: The text to speak. JSON-encoded before injection so it
            survives quotes, newlines, and special characters.
        autoplay: If True, speech starts immediately. If False, only the
            "Replay question" button speaks. Some browsers block autoplay
            without prior user interaction; the button is the safety net.
        voice_hint: Language hint passed to SpeechSynthesisUtterance. Use
            "en" or "en-US" for English voices.
    """
    safe_text = json.dumps(text)
    safe_lang = json.dumps(voice_hint)
    uid = uuid.uuid4().hex[:8]
    autoplay_flag = "true" if autoplay else "false"

    component_html = f"""
    <div style="margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;">
      <button
        id="replay_{uid}"
        type="button"
        style="
          background: #f0f2f6;
          border: 1px solid #cbd5e1;
          border-radius: 6px;
          padding: 6px 12px;
          font-size: 13px;
          cursor: pointer;
          color: #334155;
        "
      >
        🔊 Replay question
      </button>
      <span id="status_{uid}" style="margin-left: 8px; font-size: 12px; color: #64748b;"></span>
    </div>
    <script>
      (function() {{
        const text = {safe_text};
        const lang = {safe_lang};
        const shouldAutoplay = {autoplay_flag};
        const btn = document.getElementById("replay_{uid}");
        const statusEl = document.getElementById("status_{uid}");

        // Guard flags. autoplayDone prevents the autoplay path from firing
        // twice when both voiceschanged AND the timeout fallback resolve.
        // userTriggered isn't gated, clicking the replay button always
        // restarts speech.
        let autoplayDone = false;

        function setStatus(msg) {{
          if (statusEl) statusEl.textContent = msg;
        }}

        // Strictly female English voices. The list is ordered by preference
        // and we fall back to a name-pattern match if none of the exact
        // names are installed. This is what fixes the "male voice on
        // re-record" bug: previously the preferred list mixed Daniel/Alex
        // (male) in, and on re-mount when voices weren't loaded yet the
        // browser fell back to its system default (often a male voice).
        const FEMALE_VOICE_NAMES = [
          "Google US English",
          "Microsoft Aria Online (Natural) - English (United States)",
          "Microsoft Jenny Online (Natural) - English (United States)",
          "Microsoft Zira - English (United States)",
          "Microsoft Aria - English (United States)",
          "Samantha",
          "Karen",
          "Moira",
          "Tessa",
          "Victoria",
          "Fiona",
          "Allison",
          "Ava",
          "Susan"
        ];
        // Heuristic: voice names containing any of these tokens are
        // generally female across vendors. Used only when no exact match
        // hits, as a last-resort fallback.
        const FEMALE_NAME_HINTS = [
          "female", "aria", "jenny", "zira", "samantha", "karen",
          "moira", "tessa", "victoria", "fiona", "allison", "ava",
          "susan", "joanna", "salli", "kimberly", "amy", "emma"
        ];

        function pickVoice() {{
          const voices = window.speechSynthesis.getVoices();
          if (!voices || voices.length === 0) return null;

          // Restrict to English-language voices first so we don't pick a
          // female voice that speaks the text in another accent badly.
          const english = voices.filter(v => v.lang && v.lang.toLowerCase().startsWith("en"));
          const pool = english.length > 0 ? english : voices;

          // 1. Exact name match (preferred order).
          for (const name of FEMALE_VOICE_NAMES) {{
            const v = pool.find(v => v.name === name);
            if (v) return v;
          }}
          // 2. Name-hint fallback.
          for (const hint of FEMALE_NAME_HINTS) {{
            const v = pool.find(v => v.name.toLowerCase().includes(hint));
            if (v) return v;
          }}
          // 3. Last resort: first English voice. Better than nothing,
          // even if its gender is unknown.
          return pool[0];
        }}

        function doSpeak() {{
          if (!("speechSynthesis" in window)) {{
            setStatus("Voice playback not supported in this browser.");
            return;
          }}
          // Cancel any in-flight speech (e.g. from a stale component on
          // the previous Streamlit rerun). This is the line that ensures
          // we never have two voices talking over each other.
          window.speechSynthesis.cancel();
          const utter = new SpeechSynthesisUtterance(text);
          const voice = pickVoice();
          if (voice) utter.voice = voice;
          utter.lang = lang;
          utter.rate = 0.95;
          utter.pitch = 1.0;
          utter.onstart = () => setStatus("Speaking...");
          utter.onend = () => setStatus("");
          utter.onerror = () => setStatus("");
          window.speechSynthesis.speak(utter);
        }}

        // Wait until voices are actually loaded, THEN speak. If we don't
        // do this, pickVoice() runs against an empty list and returns
        // null, leaving the browser to pick whatever default it wants
        // (Chrome on Mac picks a male voice). Polling instead of relying
        // solely on voiceschanged because that event doesn't always fire
        // on subsequent component mounts in the same tab.
        function whenVoicesReady(cb, maxWaitMs) {{
          const start = Date.now();
          function check() {{
            const voices = window.speechSynthesis.getVoices();
            if (voices && voices.length > 0) {{
              cb();
              return;
            }}
            if (Date.now() - start > maxWaitMs) {{
              // Give up and speak anyway. Better than silence.
              cb();
              return;
            }}
            setTimeout(check, 50);
          }}
          // Nudge some browsers to load the voice list.
          window.speechSynthesis.getVoices();
          if (window.speechSynthesis.addEventListener) {{
            window.speechSynthesis.addEventListener("voiceschanged", check, {{ once: true }});
          }}
          check();
        }}

        function tryAutoplay() {{
          // Only autoplay once per component instance. Without this guard,
          // the question would start playing, get cancelled, then restart,
          // exactly the "cut off and re-asked" bug.
          if (autoplayDone) return;
          autoplayDone = true;
          doSpeak();
        }}

        // The replay button always speaks the correct voice, regardless
        // of autoplay state. Wraps doSpeak in the voices-ready wait so
        // clicking replay shortly after page load doesn't fall through
        // to the browser default voice.
        if (btn) {{
          btn.addEventListener("click", function() {{
            whenVoicesReady(doSpeak, 1500);
          }});
        }}

        if (!shouldAutoplay) return;

        // Wait up to 1.5s for voices, then autoplay. The autoplayDone
        // guard ensures we only speak once even if multiple readiness
        // signals arrive.
        whenVoicesReady(tryAutoplay, 1500);
      }})();
    </script>
    """
    components.html(component_html, height=42)
