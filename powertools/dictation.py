"""Dictation flow: toggle starts recording; toggle again stops, transcribes, cleans up and pastes.

A text another computer plays as a signal (modem.py) is noticed while it is recorded: the recording then stops by
itself at the end of the signal and the exact text is pasted, without Whisper, clean-up or replacements."""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

import numpy as np

from . import modem, textproc
from .engine import Result

log = logging.getLogger("powertools.dictation")
MIN_AUDIO_S = 0.4
LISTEN_S = 0.15                 # how often a running recording is searched for a signal


class Dictation:
    def __init__(self, settings, engine, recorder, store, deliver: Callable, on_state: Callable[[str], None],
                 cleaner: Callable[[str], tuple[str, str]] | None = None):
        self.settings, self.engine, self.recorder, self.store = settings, engine, recorder, store
        self.deliver = deliver
        self.cleaner = cleaner        # the local model's clean-up (Settings > dictation_cleanup); text -> (text, note)
        self.on_state = on_state      # "idle" | "recording" | "transcribing" | "error"
        self.state = "idle"
        self.last: dict = {}
        self.pending = 0
        self.target = ""              # where the text of this recording goes: "" = the active window, "window" = our own
        self._seq = 0
        self._signal: modem.Listener | None = None   # of the running recording
        self._lock = threading.RLock()  # the result callback may run inside toggle() (fast engine, tests)

    def _set(self, state: str) -> None:
        self.state = state
        try:
            self.on_state(state)
        except Exception:
            log.exception("state listener failed")

    def toggle(self, target: str = "") -> str:
        """Start or stop. `target` counts at the start: "window" hands the text to our window instead of pasting it."""
        with self._lock:
            if self.state == "recording":
                return self._stop()
            self.target = target
            return self._start()

    def _start(self) -> str:
        if self.engine.state == "error":
            self.engine.retry()      # what failed (a download, a full GPU) may work now
            return self._fail("Whisper is not available, trying to load it again: " + self.engine.info.get("error", ""))
        try:
            self.recorder.start(self.settings["input_device"])
        except Exception as e:
            log.exception("microphone failed")
            return self._fail(f"microphone: {e}")
        self._signal = modem.Listener()
        self._set("recording")
        threading.Thread(target=self._listen, args=(self._signal,), name="signal", daemon=True).start()
        return self.state

    def _listen(self, signal: modem.Listener) -> None:
        """Look for a signal while recording; stop the recording when all of it is there."""
        blocks = 0
        try:
            while True:
                time.sleep(LISTEN_S)
                with self._lock:             # _stop feeds the rest under the same lock
                    if self._signal is not signal or self.state != "recording":
                        return
                    new = self.recorder.since(blocks)
                    if new:
                        blocks += len(new)
                        signal.feed(np.concatenate(new, axis=0).flatten())
                    if signal.complete:
                        self._stop()
                        return
        except Exception:
            log.exception("listening for a signal failed")   # the recording goes on as speech

    def _fail(self, error: str) -> str:
        self._show({"error": error}, self.target)
        self._set("error")
        return self.state

    def _show(self, last: dict, to: str) -> None:
        self._seq += 1
        self.last = {**last, "to": to, "seq": self._seq}

    def _stop(self) -> str:
        try:
            audio = self.recorder.stop()
        except Exception as e:               # unplugged meanwhile
            log.exception("microphone failed")
            return self._fail(f"microphone: {e}")
        if len(audio) / 16000 < MIN_AUDIO_S:
            self._set("idle")
            return self.state
        self.pending += 1
        self._set("transcribing")
        s = self.settings
        to = self.target
        if self._has_signal(audio):
            threading.Thread(target=self._receive, args=(audio, self._signal.header, to), name="decode", daemon=True).start()
            return self.state
        self.engine.submit(audio, lambda r: self._done(r, to), language=s["language"], beam_size=s["beam_size"],
                           initial_prompt=textproc.vocabulary_prompt(s["vocabulary"]))
        return self.state

    def _has_signal(self, audio) -> bool:
        try:
            self._signal.feed(audio[self._signal.fed:])
            return self._signal.header is not None or self._signal.heard
        except Exception:
            log.exception("listening for a signal failed")
            return False

    def _receive(self, audio, header: modem.Header | None, to: str) -> None:
        started = time.time()

        def text() -> dict:
            got = modem.decode(audio, header)
            log.info("signal: %d characters, %d of %d bytes corrected", len(got.text), got.corrected, got.sent)
            return self._deliver(got.text, got.text, to, "signal", len(audio) / modem.RATE, time.time() - started)
        self._conclude(text, to)

    def _done(self, r: Result, to: str) -> None:
        if not r.error and r.text and self.cleaner and self.settings["dictation_cleanup"]:
            # the model may take seconds: not on the Whisper thread (meeting chunks wait behind it)
            threading.Thread(target=self._finish, args=(r, to), name="cleanup", daemon=True).start()
        else:
            self._finish(r, to)

    def _finish(self, r: Result, to: str) -> None:
        self._conclude(lambda: {"error": r.error} if r.error else self._hand_over(r, to), to)

    def _conclude(self, work: Callable[[], dict], to: str) -> None:
        try:
            self._show(work(), to)
        except modem.SignalError as e:
            log.warning("signal: %s", e)
            self._show({"error": f"received text: {e}"}, to)
        except Exception as e:
            log.exception("dictation failed")
            self._show({"error": f"{type(e).__name__}: {e}"}, to)
        with self._lock:
            self.pending -= 1
            still_busy = self.state == "recording" or self.pending > 0
        if not still_busy:
            self._set("error" if "error" in self.last and "text" not in self.last else "idle")

    def _hand_over(self, r: Result, to: str) -> dict:
        """Clean, paste and keep the text; what the window shows. A paste that fails is said; the text is in the history."""
        raw = textproc.tidy(r.text)
        text, note = raw, ""
        if raw and self.cleaner and self.settings["dictation_cleanup"]:
            text, note = self.cleaner(raw)
        text = textproc.apply_replacements(text, self.settings["replacements"])
        if not text:
            return {"text": "", "note": "no speech detected"}
        return {**self._deliver(raw, text, to, r.language, r.audio_s, r.took_s), **({"note": note} if note else {})}

    def _deliver(self, raw: str, text: str, to: str, language: str, audio_s: float, took_s: float) -> dict:
        error = ""
        try:
            if to != "window":
                self.deliver(text, paste=self.settings["paste"], restore=self.settings["restore_clipboard"])
        except Exception as e:
            log.exception("paste failed")
            error = f"paste: {e} (the text is in the history)"
        item_id = self.store.add(raw, text, language, audio_s, took_s)
        return {"id": item_id, "text": text, "language": language, "audio_s": round(audio_s, 1), "took_s": round(took_s, 2),
                **({"error": error} if error else {})}
