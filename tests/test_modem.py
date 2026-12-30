"""Text as sound (modem.py) over a simulated cable, and how the dictation receives it."""
import hashlib
import threading
import time

import numpy as np
import pytest

from powertools import modem
from powertools.config import Settings
from powertools.dictation import Dictation
from powertools.engine import Result

CODE = "def f(x):\n\tif x != 0 && y:\n        return {'a_b': [1, 2]}  # zażółć → ✓\r\n\n" + "\n".join(
    hashlib.sha256(bytes([i])).hexdigest() for i in range(60))       # little to compress: several blocks and segments


def line(text, safe=False, noise=0.0, gain=1.0, ppm=0, lose=0, before=9000):
    """What the other computer records: resampled, louder or quieter, noisy, on another clock, with samples lost."""
    x = modem.encode(text, safe, rate=16000).astype(float)
    if ppm:
        fine = modem.encode(text, safe, rate=128000)
        x = np.interp(np.arange(0, len(x) - 1, 1 + ppm * 1e-6) * 8, np.arange(len(fine)), fine)
    if lose:
        x = np.delete(x, slice(len(x) // 2, len(x) // 2 + lose))
    x = np.concatenate([np.zeros(before), x, np.zeros(3000)]) * gain
    x += np.random.default_rng(7).normal(0, noise * abs(gain) * modem.RMS + 1e-9, len(x))
    return np.clip(x, -1, 1).astype(np.float32)


@pytest.mark.parametrize("safe", [False, True])
@pytest.mark.parametrize("channel", [{}, {"noise": 0.3}, {"gain": -0.01}, {"gain": 6}, {"ppm": 200}, {"ppm": -200}, {"lose": 700}])
def test_the_text_arrives_exactly(safe, channel):
    assert modem.receive(line(CODE, safe, **channel)).text == CODE


def test_one_character_and_the_senders_rate():
    assert modem.receive(line("x")).text == "x"
    assert len(modem.encode(CODE, rate=48000)) == 3 * len(modem.encode(CODE, rate=16000))
    with pytest.raises(ValueError):
        modem.encode("")
    with pytest.raises(ValueError):
        modem.encode("x", rate=44100)


def test_damage_is_an_error_and_never_a_wrong_text():
    with pytest.raises(modem.SignalError, match="too damaged"):
        modem.receive(line(CODE, noise=0.8))
    whole = line(CODE)
    with pytest.raises(modem.SignalError, match="cut off"):
        modem.receive(whole[:len(whole) * 2 // 3])


def test_a_transmission_without_a_readable_beginning_is_not_taken_for_speech():
    x = line(CODE)
    x[9000 + 11 * modem.SYM:9000 + 14 * modem.SYM] = 0
    with pytest.raises(modem.SignalError, match="beginning"):
        modem.receive(x)


def test_speech_like_sound_is_no_signal():
    r = np.random.default_rng(3)
    t = np.arange(16000 * 5) / 16000
    voiced = sum(np.sin(2 * np.pi * 140 * k * t + r.random()) / k for k in range(1, 30)) * (np.sin(9 * t) > 0) * 0.1
    assert modem.receive((voiced + r.normal(0, 0.01, len(t))).astype(np.float32)) is None
    assert modem.receive(np.zeros(16000, np.float32)) is None


def test_reed_solomon_repairs_half_of_its_parity():
    r = np.random.default_rng(5)
    data = r.integers(0, 256, (4, 120), dtype=np.uint8)
    sent = modem.rs_encode(data, 32)
    for i, block in enumerate(sent):
        for place in r.choice(152, 16 if i else 40, replace=False):
            block[place] ^= r.integers(1, 256)
    got, fixed, lost = modem.rs_decode(sent, 32)
    assert lost == 1 and fixed == 48 and (got[1:] == data[1:]).all()


# ---------------------------------------------------------------- dictation
class Cable:
    """A recorder that hears `audio` faster than in real time."""
    level = 0.0

    def __init__(self, audio):
        self.blocks, self.heard = [b[:, None] for b in np.array_split(audio, 20)], 0

    def start(self, name):
        self.heard = 0

    def since(self, blocks):
        self.heard = min(len(self.blocks), self.heard + 4)
        return self.blocks[blocks:self.heard]

    def stop(self):
        return np.concatenate(self.blocks[:max(self.heard, 10)]).flatten()


class Whisper:
    state, info, calls = "ready", {}, 0

    def submit(self, audio, done, **k):
        self.calls += 1
        done(Result("hello there", "en", 1, 0.1))


class Store:
    def __init__(self):
        self.rows = []

    def add(self, *row):
        self.rows.append(row)
        return len(self.rows)


@pytest.fixture()
def make(tmp_path, monkeypatch):
    monkeypatch.setattr("powertools.dictation.LISTEN_S", 0.01)

    def build(audio):
        idle, pasted = threading.Event(), []
        s = Settings(tmp_path / "s.json")
        s.update({"replacements": [{"from": "return", "to": "WRONG"}], "dictation_cleanup": True})
        d = Dictation(s, Whisper(), Cable(audio), Store(), lambda text, **k: pasted.append(text),
                      lambda state: idle.set() if state in ("idle", "error") else None, cleaner=lambda t: ("WRONG", ""))
        return d, pasted, idle
    return build


def test_a_signal_ends_the_dictation_itself_and_is_pasted_untouched(make):
    d, pasted, idle = make(line(CODE))
    assert d.toggle() == "recording"
    assert idle.wait(10)
    assert pasted == [CODE] and d.state == "idle" and d.engine.calls == 0
    assert d.last["language"] == "signal" and d.store.rows[0][:2] == (CODE, CODE)


def test_a_signal_stopped_too_early_says_so_and_pastes_nothing(make):
    d, pasted, idle = make(line(CODE))
    d.toggle(); d.toggle()
    assert idle.wait(10)
    assert pasted == [] and d.state == "error" and "cut off" in d.last["error"]


def test_speech_still_goes_to_whisper(make):
    d, pasted, idle = make(np.random.default_rng(1).normal(0, 0.05, 32000).astype(np.float32))
    d.toggle()
    time.sleep(0.2)
    assert d.state == "recording"
    d.toggle()
    assert idle.wait(10) and d.engine.calls == 1
