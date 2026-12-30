"""Text from a cable, received without any key: apart from the dictation, and off unless it was turned on."""
import sys
import time
import types

import numpy as np
import pytest

from powertools import app as app_module
from powertools import audio, modem, reception
from powertools.config import Settings
from powertools.dictation import Dictation
from tests.test_app_core import FakeEngine, FakeRecorder
from tests.test_modem import CODE, line

HUM = np.random.default_rng(2).normal(0, 0.001, 48000).astype(np.float32)


class Cable:
    """An input that plays `audio` faster than in real time, then a quiet line (or nothing more: `dead`)."""
    level = 0.0

    def __init__(self):
        self.blocks, self.dead, self.plugged, self.opened, self.active = [], False, True, 0, False

    def play(self, audio):
        self.blocks += [b[:, None] for b in np.array_split(audio, 20)]

    def start(self, name, strict=False):
        assert strict and name == "Cable"
        if not self.plugged:
            raise LookupError("it is not connected")
        self.opened, self.active = self.opened + 1, True

    def take(self):
        out, self.blocks = self.blocks[:4], self.blocks[4:]
        return out or ([] if self.dead else [HUM[:1600, None]])

    def stop(self):
        self.active = False


class Store:
    def __init__(self):
        self.rows = []

    def add(self, *row):
        self.rows.append(row)
        return len(self.rows)


def until(what):
    end = time.monotonic() + 10
    while not what():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


@pytest.fixture()
def m(tmp_path, monkeypatch):
    for name, value in (("LISTEN_S", 0.01), ("RETRY_S", 0.05), ("HEADER_S", 0.05), ("LATE_S", 0.3), ("DEAD_S", 0.3)):
        monkeypatch.setattr(reception, name, value)
    s, states, pasted, said = Settings(tmp_path / "s.json"), [], [], []
    s.update({"replacements": [{"from": "return", "to": "WRONG"}]})
    speech = Dictation(s, FakeEngine("speech"), FakeRecorder(2.0), Store(), lambda text, **k: pasted.append(text), lambda state: None)
    r = reception.Reception("Cable", Cable(), speech, Store(), s, lambda text, **k: pasted.append(text), states.append,
                            lambda title, why: said.append(why))
    yield types.SimpleNamespace(r=r, cable=r.recorder, speech=speech, states=states, pasted=pasted, said=said)
    r.stop()
    assert not r._thread.is_alive() and not r.recorder.active


def test_signals_are_pasted_by_themselves_one_after_another(m):
    m.speech.engine.state = "error"                                 # Whisper is not needed
    m.r.start()
    m.cable.play(np.tile(HUM, 4))
    m.cable.play(line(CODE, noise=0.05))
    m.cable.play(line("second"))
    until(lambda: len(m.pasted) == 2)
    assert m.pasted == [CODE, "second"] and m.states == ["receiving", "idle"] * 2 and m.said == []
    assert m.r.store.rows[0][:3] == (CODE, CODE, "signal") and m.speech.engine.calls == []


def test_a_quiet_line_keeps_little_and_shows_nothing(m):
    m.r.start()
    m.cable.play(np.tile(HUM, 10))
    until(lambda: not m.cable.blocks)
    time.sleep(0.1)
    assert len(m.r._kept) <= reception.KEEP and m.states == [] and m.cable.opened == 1


def test_a_signal_during_speech_waits_and_leaves_its_pill_alone(m):
    m.speech.toggle()
    m.r._open = lambda: m.cable.start("Cable", strict=True) or True     # was open before the speech began
    m.r.start()
    m.cable.play(line(CODE))
    until(lambda: m.r.store.rows)
    time.sleep(0.05)
    assert m.pasted == [] and m.states == []
    m.speech.toggle()
    until(lambda: len(m.pasted) == 2)
    assert m.pasted == ["speech", CODE]


def test_a_lost_beginning_is_said_once(m):
    x = line(CODE)
    x[9000 + 11 * modem.SYM:9000 + 14 * modem.SYM] = 0
    m.r.start()
    m.cable.play(x)
    until(lambda: m.said and not m.cable.blocks)
    time.sleep(0.2)
    assert len(m.said) == 1 and "beginning" in m.said[0] and m.states == ["error"]
    m.cable.play(line("again"))
    until(lambda: m.pasted == ["again"])


def test_a_cable_pulled_out_and_put_back(m):
    x = line(CODE)
    m.cable.dead = True
    m.r.start()
    m.cable.play(x[:len(x) * 2 // 3])
    until(lambda: m.said)
    assert "cut off" in m.said[0] and m.pasted == [] and m.states[-1] == "error"
    m.cable.plugged = False
    until(lambda: not m.cable.active)
    time.sleep(0.1)
    m.cable.plugged, m.cable.dead = True, False
    until(lambda: m.cable.active)
    m.cable.play(x)
    until(lambda: m.pasted == [CODE])
    assert len(m.said) == 1                                         # a missing cable is no message


def test_the_input_is_not_searched_for_while_speech_is_recorded(m):
    m.speech.toggle()
    assert not m.r._open() and m.cable.opened == 0


# ---------------------------------------------------------------- the switch
def test_the_command_line_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("POWERTOOLS_HOME", str(tmp_path))
    s, said, inputs = Settings(), [], ["Microphone (Laptop)", "Microphone (USB cable)"]

    def run(device=""):
        said.clear()
        return reception.configure(device, s, inputs, said.append)
    assert run() == 0 and said[0] == "Off." and reception.load() == ""
    assert run("microphone") == 1 and run("nothing") == 1 and reception.load() == ""
    assert run("usb") == 0 and "real microphone" in said[1] and reception.load() == inputs[1]
    s.update({"input_device": inputs[0]})
    assert run("usb") == 0 and len(said) == 1
    assert run("off") == 0 and reception.load() == ""


def test_the_app_opens_no_input_unless_it_is_on(tmp_path, monkeypatch):
    monkeypatch.setenv("POWERTOOLS_HOME", str(tmp_path))
    started = []
    monkeypatch.setattr(reception.Reception, "start", lambda self: started.append(self.device))
    a = app_module.App(selftest=True)
    a._start_reception()
    assert started == [] and a.reception is None
    reception._file().write_text('{"device": "Cable"}')
    a._start_reception()
    assert started == ["Cable"] and a._level() == 0.0 and a.busy() == ""
    a.reception.receiving = True
    assert a.busy()
    assert "signal" not in " ".join(a.settings.all())
    a.store.close()


def test_a_device_is_looked_up_in_a_fresh_list_and_never_replaced(monkeypatch):
    calls, plugged = [], [{"name": "Laptop", "max_input_channels": 1, "hostapi": 0}]
    fake = types.SimpleNamespace(_terminate=lambda: calls.append("end"), _initialize=lambda: calls.append("start"),
                                 query_devices=lambda: plugged, default=types.SimpleNamespace(hostapi=0))
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    with pytest.raises(LookupError):
        audio.find_device("Cable")
    plugged.append({"name": "Cable", "max_input_channels": 2, "hostapi": 0})
    assert audio.find_device("Cable") == 1 and calls == ["end", "start"] * 2


def test_taking_blocks_empties_the_recording():
    r = audio.Recorder()
    r._chunks = [1, 2]
    assert r.take() == [1, 2] and r.take() == []
