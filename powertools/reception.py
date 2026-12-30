"""Exact text from another computer through a cable in an audio input (the signal of modem.py), without any key.

Off unless `powertools.cmd --signal "<input>"` was run: without signal.json no input is opened and nothing is shown.
When on, that input is listened to all the time; a signal starts the reception, ends it and is pasted into the active
window. Only the last seconds are kept in memory until a signal begins. Independent of Whisper and of the
dictation's microphone.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import time
from typing import Callable

import numpy as np

from . import files, modem
from .config import data_dir

log = logging.getLogger("powertools.reception")
LISTEN_S = 0.15                 # how often the input is searched
KEEP = 2 * modem.RATE           # samples kept while there is no signal (a header needs far less)
HEADER_S = 1.5                  # from a sync symbol to a readable header; later its beginning is lost
LATE_S = 3                      # the input stopped delivering: how long after the expected end to give up
QUIET_S = 3                     # after a lost signal: its remaining sync symbols are not reported again
DEAD_S = 3                      # no samples at all: unplugged, or the laptop slept
ZERO_S = 60                     # only exact zeros: maybe a stream that outlived its cable
RETRY_S = 10                    # how often a missing input is looked for


# ------------------------------------------------------------------ the switch: a file of its own, not a setting
def _file():
    return data_dir() / "signal.json"


def load() -> str:
    """The name of the input, "" when it is off."""
    return str(files.load_json(_file()).get("device") or "")


def configure(device: str, settings, devices: list[str], say: Callable[[str], None] = print) -> int:
    """The command line: "" shows the state, "off" turns it off, else (a part of) the name of an input."""
    listing = "Inputs:" + "".join(f"\n  {d}" for d in devices)
    if device.lower() == "off":
        _file().unlink(missing_ok=True)
        say("Off. Restart powertools.")
        return 0
    if not device:
        now = load()
        say(f"On: listening to '{now}'" + ("." if now in devices else ", which is not connected now.") if now else "Off.")
        say(listing)
        return 0
    found = [d for d in devices if d == device] or [d for d in devices if device.lower() in d.lower()]
    if len(found) != 1:
        say(f"{'More than one input' if found else 'No input'} matches '{device}'. {listing}")
        return 1
    files.save_json(_file(), {"device": found[0]})
    say(f"On: listening to '{found[0]}'. Restart powertools.")
    if settings["input_device"] in ("", found[0]):
        say(f"Speech ({settings['hotkey']}) uses {'the same input' if settings['input_device'] else 'the Windows default microphone'}: "
            "choose your real microphone in Settings, so that it never listens to the cable.")
    return 0


# ------------------------------------------------------------------ receiving
class Reception:
    def __init__(self, device: str, recorder, dictation, store, settings, deliver: Callable,
                 on_state: Callable[[str], None], notify: Callable[[str, str], None]):
        self.device, self.recorder, self.dictation, self.store = device, recorder, dictation, store
        self.settings, self.deliver, self.on_state, self.notify = settings, deliver, on_state, notify
        self.receiving = False                # a signal is coming in now
        self._quit = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="signal", daemon=True)
        self._restart()

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._quit.set()
        if self._thread.is_alive():
            self._thread.join(3)
        self._close()

    def _restart(self) -> None:
        """Forget what was heard: wait for the next signal."""
        self._listener, self._kept, self._heard, self._deadline = modem.Listener(), np.zeros(0, np.float32), 0.0, 0.0

    # ------------------------------------------------------------------ the input
    def _open(self) -> bool:
        with self.dictation._lock:            # looking for the input restarts PortAudio: never under a speech recording
            if self.dictation.recorder.active:
                return False
            try:
                self.recorder.start(self.device, strict=True)
                return True
            except Exception as e:
                log.debug("the input %r is not available: %s", self.device, e)
                return False

    def _close(self) -> None:
        try:
            self.recorder.stop()
        except Exception:                     # unplugged meanwhile
            log.debug("closing the input failed", exc_info=True)

    def _watch(self) -> None:
        said = None
        while not self._quit.is_set():
            is_open = self._open()
            if is_open is not said:
                said = is_open
                log.info("signal: %s '%s'", "listening to" if is_open else "waiting for", self.device)
            if not is_open:
                self._quit.wait(RETRY_S)
                continue
            try:
                self._listen()
            except Exception:
                log.exception("receiving failed")
                self._quit.wait(1)
            self._show(False)
            self._restart()
            self._close()

    def _listen(self) -> None:
        """Until the input is dead or we quit."""
        alive = sound = time.monotonic()
        quiet_until = 0.0
        while not self._quit.wait(LISTEN_S):
            now = time.monotonic()
            new = self.recorder.take()
            if new:
                alive = now
                samples = np.concatenate(new, axis=0).flatten()
                if samples.any():
                    sound = now
                self._listener.feed(samples)
                self._kept = np.concatenate([self._kept, samples])
            header, listener = self._listener.header, self._listener
            if header:
                if not self._deadline:
                    self._deadline = now + max(0, header.end - listener.fed) / modem.RATE + LATE_S
                    self._show(True)
                if listener.complete or now > self._deadline:
                    self._finish(header)
                    self._restart()
                    alive = sound = time.monotonic()
                continue
            self._kept = self._kept[-KEEP:]
            if listener.heard:
                self._heard = self._heard or now
                if now - self._heard > HEADER_S:
                    self._restart()
                    if now > quiet_until:
                        self._fail("the beginning of the signal is damaged or cut off, send it again")
                    quiet_until = now + QUIET_S
            elif now - alive > DEAD_S or now - sound > ZERO_S:
                return

    # ------------------------------------------------------------------ the text
    def _finish(self, header: modem.Header) -> None:
        base = self._listener.fed - len(self._kept)
        try:
            got = modem.decode(self._kept, dataclasses.replace(header, start=header.start - base))
        except modem.SignalError as e:
            self._show(False)
            return self._fail(str(e))
        log.info("signal: %d characters, %d of %d bytes corrected", len(got.text), got.corrected, got.sent)
        self._show(False)
        try:
            self.store.add(got.text, got.text, "signal", (header.end - header.start) / modem.RATE, 0)
            while self.dictation.state == "recording" or self.dictation.pending:      # speech is pasted first
                if self._quit.wait(0.1):
                    return
            self.deliver(got.text, paste=self.settings["paste"], restore=self.settings["restore_clipboard"])
        except Exception as e:
            log.exception("paste failed")
            self._fail(f"paste: {e} (the text is in the history)")

    def _show(self, on: bool) -> None:
        if on != self.receiving:
            self.receiving = on
            self._pill("receiving" if on else "idle")

    def _pill(self, state: str) -> None:
        with self.dictation._lock:            # while speech runs, the pill is its own
            if self.dictation.state in ("idle", "error"):
                self.on_state(state)

    def _fail(self, why: str) -> None:
        log.warning("signal: %s", why)
        self._pill("error")
        self.notify("Nothing received", why)
