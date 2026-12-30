"""Text as sound: a one-way modem for a cable between another computer's audio output and this one's microphone input.

encode(text) -> samples to play; Listener finds a transmission in a recording; decode(audio, header) -> the exact text.
The text is compressed (zlib), cut into Reed-Solomon blocks, interleaved and sent as OFDM: 36 ms symbols, differential
phase on many carriers, so level, polarity, a fixed phase response and slightly different sample clocks do not matter.
A known sync symbol before every 32 symbols finds the place again when the sound card dropped samples. A SHA-256
fingerprint of the text decides at the end: the text is exact or there is an error, never "almost right".

Only numpy and the standard library: the sending computer uses a copy of this one file.
"""

from __future__ import annotations

import hashlib
import struct
import zlib
from dataclasses import dataclass

import numpy as np

RATE = 16000                    # the receiver's rate (what the dictation records); the sender may use a multiple of it
N, CP = 512, 64                 # samples of a symbol and of its cyclic prefix
SYM = N + CP
SEGMENT = 32                    # data symbols between two sync symbols
LEAD, TAIL = 10, 3              # symbols of filler: the input's level control settles, the player may fade out
MAX_TEXT = 4_000_000            # bytes after decompression: a wrong or hostile stream cannot fill the memory
RMS, PEAK = 0.16, 0.6
FOUND = 0.35                    # normalised correlation with the sync symbol (speech: up to 0.28); the header's CRC decides
SURE = 0.5                      # this much is a transmission even when its header cannot be read


class SignalError(ValueError):
    """A transmission was there, but its text could not be restored."""


@dataclass(frozen=True)
class Mode:
    first: int                  # first carrier (31.25 Hz each)
    carriers: int
    bits: int                   # per carrier and symbol: 1 = DBPSK, 2 = DQPSK
    parity: int                 # Reed-Solomon bytes per block; half of them may be wrong

    @property
    def symbol_bytes(self) -> int:
        return self.carriers * self.bits // 8


FAST = Mode(12, 192, 2, 64)     # 375-6340 Hz, about 970 bytes/s after correction
SAFE = Mode(16, 96, 1, 128)     # 500-3470 Hz, about 160 bytes/s: for a noisy or narrow path
MODES = (FAST, SAFE)

_HEAD = struct.Struct(">2sBBI8s")           # magic, mode, reserved, payload bytes, fingerprint
_HEAD_DATA, _HEAD_ALL = _HEAD.size + 4, 48  # + CRC32, + Reed-Solomon up to 48 bytes
_HEAD_SYMBOLS = _HEAD_ALL // SAFE.symbol_bytes
_HEAD_SPAN = (1 + _HEAD_SYMBOLS) * SYM + CP


# ------------------------------------------------------------------ Reed-Solomon over GF(256), polynomial 0x11d
_EXP = np.zeros(512, np.uint8)
_LOG = np.zeros(256, np.int32)
_x = 1
for _i in range(255):
    _EXP[_i] = _EXP[_i + 255] = _x
    _LOG[_x] = _i
    _x = (_x << 1) ^ (0x11D if _x & 0x80 else 0)


def _mul(a, b):
    a, b = np.asarray(a, np.uint8), np.asarray(b, np.uint8)
    return np.where((a == 0) | (b == 0), 0, _EXP[_LOG[a] + _LOG[b]]).astype(np.uint8)


def _m(a: int, b: int) -> int:
    return int(_EXP[_LOG[a] + _LOG[b]]) if a and b else 0


def _generator(parity: int) -> list[int]:
    g = [1]
    for i in range(parity):
        root = int(_EXP[i])
        g = [a ^ _m(b, root) for a, b in zip(g + [0], [0] + g)]
    return g


def rs_encode(data: np.ndarray, parity: int) -> np.ndarray:
    """(blocks, k) bytes -> (blocks, k + parity)."""
    g = np.array(_generator(parity)[1:], np.uint8)
    rest = np.zeros((len(data), parity), np.uint8)
    for column in data.T:
        lead = column ^ rest[:, 0]
        rest = np.concatenate([rest[:, 1:], np.zeros((len(data), 1), np.uint8)], axis=1) ^ _mul(lead[:, None], g[None])
    return np.concatenate([data, rest], axis=1)


def _syndromes(blocks: np.ndarray, parity: int) -> np.ndarray:
    s = np.zeros((len(blocks), parity), np.uint8)
    for column in blocks.T:
        s = _mul(s, _EXP[None, :parity]) ^ column[:, None]
    return s


def _errors(s: list[int], n: int) -> dict[int, int] | None:
    """{position: value to xor} for one block's syndromes, None when there are too many errors."""
    c, b, length, shift, last = [1], [1], 0, 1, 1           # Berlekamp-Massey
    for i in range(len(s)):
        d = s[i]
        for j in range(1, min(length, len(c) - 1) + 1):
            d ^= _m(c[j], s[i - j])
        if not d:
            shift += 1
            continue
        factor = _m(d, int(_EXP[255 - _LOG[last]]))
        old = c
        c = c + [0] * (len(b) + shift - len(c))
        for j, v in enumerate(b):
            c[j + shift] ^= _m(factor, v)
        if 2 * length <= i:
            length, b, last, shift = i + 1 - length, old, d, 1
        else:
            shift += 1
    if length > len(s) // 2:
        return None
    c = (c + [0] * length)[:length + 1]
    powers = np.arange(n - 1, -1, -1)                       # position -> power of its locator
    value = np.zeros(n, np.uint8)
    for coefficient in reversed(c):
        value = _mul(value, _EXP[(255 - powers) % 255]) ^ np.uint8(coefficient)
    places = np.flatnonzero(value == 0)
    if len(places) != length:
        return None
    omega = [0] * len(s)
    for i, v in enumerate(c):
        for j in range(len(s) - i):
            omega[i + j] ^= _m(v, s[j])
    out = {}
    for place in places:                                    # Forney
        power = int(powers[place])
        inverse = int(_EXP[(255 - power) % 255])
        top = bottom = 0
        for v in reversed(omega):
            top = _m(top, inverse) ^ v
        square = _m(inverse, inverse)
        for v in reversed(c[1::2]):
            bottom = _m(bottom, square) ^ v
        if not bottom:
            return None
        out[int(place)] = _m(int(_EXP[power % 255]), _m(top, int(_EXP[255 - _LOG[bottom]])))
    return out


def rs_decode(blocks: np.ndarray, parity: int) -> tuple[np.ndarray, int, int]:
    """(data, corrected bytes, blocks beyond repair)."""
    blocks, fixed = blocks.copy(), 0
    syndromes = _syndromes(blocks, parity)
    for i in np.flatnonzero(syndromes.any(axis=1)):
        errors = _errors([int(v) for v in syndromes[i]], blocks.shape[1])
        for place, v in (errors or {}).items():
            blocks[i, place] ^= v
            fixed += 1
    lost = int(_syndromes(blocks, parity).any(axis=1).sum())
    return blocks[:, :-parity], fixed, lost


# ------------------------------------------------------------------ bytes <-> symbols
def _noise(label: str, count: int) -> np.ndarray:
    """The same pseudo-random bytes on both sides, whatever the numpy version."""
    out = b"".join(hashlib.sha256(f"{label}:{i}".encode()).digest() for i in range(count // 32 + 1))
    return np.frombuffer(out[:count], np.uint8)


def _shape(payload: int, mode: Mode) -> tuple[int, int]:
    """(blocks, data bytes in each): equal blocks, so that interleaving is a transposition."""
    count = max(1, -(-payload // (255 - mode.parity)))
    return count, max(1, -(-payload // count))


_SYNC = np.exp(1j * np.pi * np.arange(FAST.carriers) ** 2 / FAST.carriers)     # a chirp: sharp to find, low peaks


def _steps(data: np.ndarray, mode: Mode) -> np.ndarray:
    """Bytes -> phase steps (symbols, carriers)."""
    bits = np.unpackbits(data).reshape(-1, mode.carriers, mode.bits).astype(float)
    if mode.bits == 1:
        return (1 - 2 * bits[..., 0]).astype(complex)
    return ((1 - 2 * bits[..., 1]) + 1j * (1 - 2 * bits[..., 0])) / np.sqrt(2)


def _bytes(steps: np.ndarray, mode: Mode) -> np.ndarray:
    bits = (steps.real < 0)[..., None] if mode.bits == 1 else np.stack([steps.imag < 0, steps.real < 0], axis=-1)
    return np.packbits(bits.reshape(-1).astype(np.uint8))


def _segment(steps: np.ndarray, mode: Mode) -> list[np.ndarray]:
    """A sync symbol and the data after it, as carrier values from FAST.first on."""
    at = mode.first - FAST.first
    rows, now = [_SYNC], _SYNC[at:at + mode.carriers]
    for step in steps:
        now = now * step
        row = np.zeros(FAST.carriers, complex)
        row[at:at + mode.carriers] = now * np.sqrt(FAST.carriers / mode.carriers)
        rows.append(row)
    return rows


def _wave(rows: np.ndarray, times: int = 1) -> np.ndarray:
    """Carrier values -> samples at RATE * times, with the cyclic prefix."""
    spectrum = np.zeros((len(rows), N * times // 2 + 1), complex)
    spectrum[:, FAST.first:FAST.first + FAST.carriers] = rows
    core = np.fft.irfft(spectrum, N * times, axis=1) * (N * times) / np.sqrt(2 * FAST.carriers) * RMS
    return np.concatenate([core[:, -CP * times:], core], axis=1).reshape(-1)


def encode(text: str, safe: bool = False, rate: int = 48000) -> np.ndarray:
    """float32 samples (mono, -1..1) that carry the text."""
    if rate % RATE:
        raise ValueError(f"the rate must be a multiple of {RATE}")
    raw = text.encode("utf-8")
    if not raw:
        raise ValueError("nothing to send")
    if len(raw) > MAX_TEXT:
        raise ValueError("the text is too long")
    mode = SAFE if safe else FAST
    payload = zlib.compress(raw, 9)
    head = _HEAD.pack(b"PT", MODES.index(mode), 0, len(payload), hashlib.sha256(raw).digest()[:8])
    head += struct.pack(">I", zlib.crc32(head))
    head = rs_encode(np.frombuffer(head, np.uint8)[None], _HEAD_ALL - _HEAD_DATA)[0] ^ _noise("head", _HEAD_ALL)

    count, size = _shape(len(payload), mode)
    data = np.zeros(count * size, np.uint8)
    data[:len(payload)] = np.frombuffer(payload, np.uint8)
    sent = rs_encode(data.reshape(count, size), mode.parity).T.reshape(-1)          # interleaved
    sent = np.concatenate([sent, np.zeros(-len(sent) % mode.symbol_bytes, np.uint8)])
    steps = _steps(sent ^ _noise("data", len(sent)), mode)

    rows = _segment(_steps(_noise("lead", LEAD * FAST.symbol_bytes), FAST), FAST)[1:]
    rows += _segment(_steps(head, SAFE), SAFE)
    for i in range(0, len(steps), SEGMENT):
        rows += _segment(steps[i:i + SEGMENT], mode)
    rows += _segment(_steps(_noise("tail", TAIL * FAST.symbol_bytes), FAST), FAST)  # its sync closes the last segment
    return np.clip(_wave(np.array(rows), rate // RATE), -PEAK, PEAK).astype(np.float32)


def seconds(samples: np.ndarray, rate: int = 48000) -> float:
    return len(samples) / rate


# ------------------------------------------------------------------ receiving
_TEMPLATE = _wave(_SYNC[None])[CP:]
_TEMPLATE = _TEMPLATE / np.sqrt(np.sum(_TEMPLATE ** 2))


def _match(x: np.ndarray) -> np.ndarray:
    """How much the N samples from each place look like the sync symbol: 0..1."""
    if len(x) < N:
        return np.zeros(0)
    x = x.astype(np.float64)
    places = len(x) - N + 1
    out = np.empty(places)
    size = 1 << 15
    spectrum = np.conj(np.fft.rfft(_TEMPLATE, size))
    step = size - N + 1
    for at in range(0, places, step):
        part = np.fft.irfft(np.fft.rfft(x[at:at + size], size) * spectrum, size)
        out[at:at + step] = part[:min(step, places - at)]
    total = np.concatenate([[0.0], np.cumsum(x * x)])
    energy = total[N:] - total[:-N]
    return np.where(energy > N * 1e-10, np.abs(out) / np.sqrt(np.maximum(energy, 1e-12)), 0.0)


def _carriers(x: np.ndarray, starts: np.ndarray, mode: Mode) -> np.ndarray:
    """Values of the mode's carriers in the symbols whose cores start at `starts` (fractions allowed)."""
    starts = starts - CP / 2                                # in the middle of the prefix: room on both sides
    whole = np.floor(starts).astype(int)
    index = whole[:, None] + np.arange(N)
    block = np.where((index >= 0) & (index < len(x)), x[np.clip(index, 0, len(x) - 1)], 0.0)
    k = np.arange(mode.first, mode.first + mode.carriers)
    return np.fft.rfft(block, axis=1)[:, k] * np.exp(2j * np.pi * k * (starts - whole)[:, None] / N)


def _phase_steps(x: np.ndarray, starts: np.ndarray, mode: Mode) -> np.ndarray:
    values = _carriers(x, starts, mode)
    return values[1:] * np.conj(values[:-1])


def _clear(steps: np.ndarray, mode: Mode) -> np.ndarray:
    """0..1 for every symbol: how close its steps are to the allowed ones."""
    unit = steps / np.maximum(np.abs(steps), 1e-12)
    return np.abs(np.mean(unit ** (2 * mode.bits), axis=1))


@dataclass(frozen=True)
class Header:
    start: int                  # where the core of the header's sync symbol begins
    mode: Mode
    payload: int
    fingerprint: bytes

    @property
    def sent(self) -> int:
        count, size = _shape(self.payload, self.mode)
        return count * (size + self.mode.parity)

    @property
    def symbols(self) -> int:
        return -(-self.sent // self.mode.symbol_bytes)

    @property
    def end(self) -> int:
        """Samples of the recording needed for the whole text (the last sync symbol included)."""
        return self.start + (1 + _HEAD_SYMBOLS + self.symbols + -(-self.symbols // SEGMENT) + 1) * SYM


def _header(x: np.ndarray, at: int, base: int) -> Header | None:
    got = _bytes(_phase_steps(x, at + SYM * np.arange(1 + _HEAD_SYMBOLS), SAFE), SAFE) ^ _noise("head", _HEAD_ALL)
    data, _, lost = rs_decode(got[None], _HEAD_ALL - _HEAD_DATA)
    raw = data[0].tobytes()
    if lost or struct.unpack(">I", raw[-4:])[0] != zlib.crc32(raw[:-4]):
        return None
    magic, mode, reserved, payload, fingerprint = _HEAD.unpack(raw[:-4])
    if magic != b"PT" or reserved or mode >= len(MODES) or not 0 < payload <= MAX_TEXT:
        return None
    return Header(base + at, MODES[mode], payload, fingerprint)


class Listener:
    """Fed with a recording as it grows; `header` is set when a transmission begins, `complete` when all of it is there.
    `heard` without a header: there was a transmission, but its beginning is damaged or cut off."""

    def __init__(self):
        self.header: Header | None = None
        self.heard = False
        self.fed = 0
        self._rest = np.zeros(0, np.float32)

    def feed(self, samples: np.ndarray) -> None:
        self.fed += len(samples)
        if self.header or not len(samples):
            return
        x = np.concatenate([self._rest, samples])
        base = self.fed - len(x)
        match = _match(x)
        self.heard = self.heard or bool(len(match) and match.max() > SURE)
        for at in self._peaks(match):
            if at + _HEAD_SPAN > len(x):
                break                                       # the header is not all here yet
            self.header = _header(x, at, base)
            if self.header:
                self._rest = x[:0]
                return
        self._rest = x[-(_HEAD_SPAN + N):]

    @staticmethod
    def _peaks(match: np.ndarray) -> list[int]:
        out: list[int] = []
        for at in np.flatnonzero(match > FOUND):
            if out and at - out[-1] < CP:
                if match[at] > match[out[-1]]:
                    out[-1] = int(at)
            else:
                out.append(int(at))
        return out

    @property
    def complete(self) -> bool:
        # samples lost by the sound card make the recording shorter, so a little of the tail is waited for, not required
        return bool(self.header) and self.fed >= self.header.end + SYM


def _anchor(x: np.ndarray, expected: float, reach: int) -> float | None:
    """The sync symbol near the expected place."""
    low = max(0, int(expected) - reach)
    match = _match(x[low:int(expected) + reach + N])
    if not len(match) or match.max() < FOUND:
        return None
    return float(low + int(np.argmax(match)))


def _read_segment(x: np.ndarray, left: float, right: float | None, count: int, mode: Mode) -> np.ndarray:
    index = np.arange(count + 1)
    if right is None:
        return _phase_steps(x, left + SYM * index, mode)
    if abs(right - left - (count + 1) * SYM) <= 8:          # only the clocks differ
        return _phase_steps(x, left + index * (right - left) / (count + 1), mode)
    # samples were lost in between: from the left up to the loss, from the right after it, split where both read best
    a = _phase_steps(x, left + SYM * index, mode)
    b = _phase_steps(x, right - SYM * (count + 1 - index), mode)
    qa = np.concatenate([[0], np.cumsum(_clear(a, mode))])
    qb = np.concatenate([[0], np.cumsum(_clear(b, mode))])
    split = int(np.argmax(qa + qb[-1] - qb))
    return np.concatenate([a[:split], b[split:]])


@dataclass(frozen=True)
class Received:
    text: str
    corrected: int              # bytes repaired
    sent: int                   # bytes on the wire


def decode(audio: np.ndarray, header: Header | None) -> Received:
    """The exact text, or SignalError (also without a header: a transmission whose beginning could not be read)."""
    if header is None:
        raise SignalError("the beginning of the signal is damaged or cut off, send it again")
    mode, steps = header.mode, []
    left = _anchor(audio, header.start + (1 + _HEAD_SYMBOLS) * SYM, 1600)
    if left is None:
        left = float(header.start + (1 + _HEAD_SYMBOLS) * SYM)
    todo = header.symbols
    while todo:
        count = min(todo, SEGMENT)
        right = _anchor(audio, left + (count + 1) * SYM, 1600)
        steps.append(_read_segment(audio, left, right, count, mode))
        left = right if right is not None else left + (count + 1) * SYM
        todo -= count
    got = _bytes(np.concatenate(steps), mode)[:header.sent]
    count, size = _shape(header.payload, mode)
    blocks = (got ^ _noise("data", len(got))).reshape(size + mode.parity, count).T
    data, corrected, lost = rs_decode(blocks, mode.parity)
    if lost:
        cut = len(audio) < header.end - SYM
        raise SignalError("the signal was cut off before its end, send it again" if cut else
                          f"the signal is too damaged ({lost} of {count} blocks), send it again"
                          + ("" if mode is SAFE else ", or in the safe mode"))
    try:
        unpack = zlib.decompressobj()
        raw = unpack.decompress(data.tobytes()[:header.payload], MAX_TEXT)
        if not unpack.eof or hashlib.sha256(raw).digest()[:8] != header.fingerprint:
            raise SignalError("the checksum of the text does not match, send it again")
        return Received(raw.decode("utf-8"), corrected, header.sent)
    except (zlib.error, UnicodeDecodeError):
        raise SignalError("the checksum of the text does not match, send it again") from None


def receive(audio: np.ndarray) -> Received | None:
    """The text of a whole recording; None when nothing was transmitted in it."""
    listener = Listener()
    listener.feed(audio)
    return decode(audio, listener.header) if listener.header or listener.heard else None
