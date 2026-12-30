"""Meeting sessions: start/stop the recorder subprocess, live transcription of 30 s chunks, the final pass with
the accurate model, the Markdown file (Me / Others, calendar metadata, marked moments) and, after it, a summary with
the key points from the chosen model.

While "Me" is muted (the mute hotkey, Ctrl+Shift+M like Teams, the Mute button, or Teams' local API where it is
allowed) the microphone track is not recorded: the file MUTED in the session folder tells the recorder to write
silence, and the muted spans (meta "muted") drop any "Me" text there.

Session folder: %LOCALAPPDATA%\\powertools\\meetings\\<id>\\ (meta.json + WAV chunks; audio is deleted after
`meeting_keep_audio_days`).
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from datetime import datetime
from pathlib import Path


from .. import export, files
from ..config import data_dir, output_dir
from ..engine import FINAL, LIVE, Result
from ..exclusions import Exclusions
from ..llm import LLMError
from . import summary

log = logging.getLogger("powertools.meetings")
EXCLUDED = "this meeting is on the list of things that are never read (Settings > Recap)"
SPEAKERS = {"me": "Me", "others": "Others"}
# a turn made only of these is someone listening ("Uh huh. Mm-hmm."), not saying something: left out of the file
BACKCHANNEL = {"uh", "huh", "uh-huh", "mm", "mhm", "mm-hmm", "hmm", "mmm"}
LINE = re.compile(r"^(?:- )?(\*\*\[\d\d:\d\d:\d\d\] [^*]+:\*\*) ?(.*)$")
ROOT = Path(__file__).resolve().parents[2]


def fmt_offset(s: float) -> str:
    s = int(s)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def merge(segments: list[dict], gap: float = 2.0) -> list[dict]:
    """Sort both tracks by time and join consecutive pieces of the same speaker."""
    out: list[dict] = []
    for s in sorted((s for s in segments if s["text"].strip()), key=lambda s: s["start"]):
        if out and out[-1]["speaker"] == s["speaker"] and s["start"] - out[-1]["end"] <= gap:
            out[-1]["text"] += " " + s["text"].strip()
            out[-1]["end"] = max(out[-1]["end"], s["end"])
        else:
            out.append({**s, "text": s["text"].strip()})
    return out


def concat_wavs(paths: list[Path], dest: Path) -> float:
    with wave.open(str(dest), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        total = 0
        for p in paths:
            with wave.open(str(p), "rb") as w:
                frames = w.readframes(w.getnframes())
                out.writeframes(frames)
                total += w.getnframes()
    return total / 16000


def drop_muted(segments: list[dict], muted: list[list[float]], pad: float = 0.5) -> list[dict]:
    """Leave out "Me" pieces said while muted in Teams (the recorder already wrote silence there; this catches
    what Whisper makes up from silence and the moment between the click and the recorder noticing it)."""
    if not muted:
        return segments

    def inside(s: dict) -> bool:
        mid = (s["start"] + s.get("end", s["start"])) / 2
        return any(a - pad <= mid <= (b if b is not None else float("inf")) + pad for a, b in muted)

    return [s for s in segments if s["speaker"] != "me" or not inside(s)]


def muted_seconds(muted: list[list[float]], total: float) -> float:
    return sum((b if b is not None else total) - a for a, b in muted or [])


def speech_stats(segments: list[dict]) -> dict:
    """Speaking time and words per track (Me / Others) from the transcript segments."""
    out = {t: {"seconds": 0.0, "words": 0} for t in SPEAKERS}
    for s in segments:
        st = out.setdefault(s["speaker"], {"seconds": 0.0, "words": 0})
        st["seconds"] = round(st["seconds"] + max(0.0, s.get("end", s["start"]) - s["start"]), 1)
        st["words"] += len(s["text"].split())
    return out


def backchannel(text: str) -> bool:
    words = re.sub(r"[^\w\s-]", " ", text.lower()).split()
    return bool(words) and all(w in BACKCHANNEL for w in words)


def meeting_markdown(meta: dict, segments: list[dict]) -> str:
    start = datetime.fromtimestamp(meta["started"]).astimezone()
    head = export.frontmatter({
        "source": "meeting",
        "title": meta["title"],
        "date": start.strftime("%Y-%m-%d %H:%M"),
        "duration_min": round(meta.get("seconds", 0) / 60),
        "participants": meta.get("attendees", []),
        "organizer": meta.get("organizer", ""),
        "speakers": "Me = my microphone; Others = everyone else (one track, not split by person)",
        "transcript": meta.get("transcript_model", ""),
        **({"me_muted_min": round(muted_seconds(meta["muted"], meta.get("seconds", 0)) / 60, 1)}
           if meta.get("muted") else {}),
    })
    out = [head, f"# {meta['title']}", ""]
    if meta.get("invite"):
        out += ["## Invitation", "", meta["invite"].strip(), ""]
    if meta.get("marks"):
        out += ["## Marked moments", ""] + [f"- {fmt_offset(m['t'])} {m.get('note', '')}".rstrip() for m in meta["marks"]] + [""]
    out += ["## Transcript", ""]
    marks = sorted(m["t"] for m in meta.get("marks", []))
    for s in segments:  # one line per turn, no blank lines: compact on screen and in a photo of the screen
        while marks and marks[0] <= s["start"]:
            out.append(f"- *** marked {fmt_offset(marks.pop(0))} ***")
        if not backchannel(s["text"]):
            out.append(f"- **[{fmt_offset(s['start'])}] {SPEAKERS.get(s['speaker'], s['speaker'])}:** {s['text']}")
    if not segments:
        out.append("_(no speech recognised)_")
    return "\n".join(out) + "\n"


def compact(md: str) -> str:
    """An older transcript file in the compact layout: turns as list items without blank lines, listening-only
    turns left out. Everything before "## Transcript" stays as it is."""
    head, sep, body = md.partition("## Transcript")
    if not sep:
        return md
    out = []
    for line in body.splitlines():
        m = LINE.match(line)
        if m:
            if not backchannel(m.group(2)):
                out.append(f"- {m.group(1)} {m.group(2)}".rstrip())
        elif line.startswith(("*** marked", "- *** marked")):
            out.append(line if line.startswith("- ") else "- " + line)
        elif line.strip() or not out or not out[-1].startswith("- "):
            out.append(line)
    return head + sep + "\n".join(out).rstrip() + "\n"


def with_calendar(md: str, title: str, attendees: list[str], organizer: str) -> str:
    """The file's front matter (and heading) with the calendar's title, attendees and organizer."""
    md = re.sub(r"(?m)^participants: .*$", lambda _: "participants: " + json.dumps(attendees, ensure_ascii=False), md, count=1)
    md = re.sub(r"(?m)^organizer: .*$", lambda _: "organizer: " + json.dumps(organizer, ensure_ascii=False), md, count=1)
    return with_title(md, title) if title else md


def with_title(md: str, title: str) -> str:
    md = re.sub(r'(?m)^title: .*$', lambda _: "title: " + json.dumps(title, ensure_ascii=False), md, count=1)
    return re.sub(r"(?m)^# .*$", lambda _: "# " + title, md, count=1)


class Session:
    def __init__(self, folder: Path, meta: dict):
        self.folder, self.meta = folder, meta
        self.live: list[dict] = meta.setdefault("live", [])
        self.finishing = False

    @property
    def id(self) -> str:
        return self.folder.name

    def save(self) -> None:
        files.save_json(self.folder / "meta.json", self.meta, indent=1)

    def view(self, with_live: bool = False) -> dict:
        keys = ("title", "status", "started", "seconds", "attendees", "organizer", "marks", "md", "error", "auto",
                "devices", "transcript_model", "stats", "summary", "summary_status", "summary_step", "summary_error",
                "muted")
        v = {"id": self.id, **{k: self.meta.get(k) for k in keys}}
        v["invite"] = (self.meta.get("invite") or "")[:600]
        v["audio"] = any((self.folder / f"{t}.wav").exists() or any(self.folder.glob(f"{t}_*.wav")) for t in SPEAKERS)
        if with_live:
            v["live"] = merge(self.live)[-200:]
        return v


class MeetingManager:
    def __init__(self, settings, engine, on_change=None, on_event=None, llm=None, root: Path | None = None):
        self.settings, self.engine, self.llm = settings, engine, llm
        self.on_change = on_change or (lambda: None)
        self.on_event = on_event or (lambda kind, session: None)  # started | stopped | saved | summarized
        self.me = lambda: ""                                       # the user's name, from the Recap once it knows it
        self.muted = False  # "Me" muted right now (hotkey, button or TeamsLink)
        self.root = root or data_dir() / "meetings"
        self.root.mkdir(parents=True, exist_ok=True)
        self.current: Session | None = None
        self.proc: subprocess.Popen | None = None
        self.levels = {"me": 0.0, "others": 0.0}
        self._lock = threading.Lock()
        self._recover()
        self.cleanup_audio()

    # ------------------------------------------------------------------ sessions on disk
    def sessions(self, limit: int = 30) -> list[Session]:
        out = []
        for d in sorted(self.root.iterdir(), reverse=True)[:limit]:
            try:
                out.append(Session(d, json.loads((d / "meta.json").read_text(encoding="utf-8"))))
            except (OSError, ValueError):
                continue
        return out

    def get(self, sid: str) -> Session:
        if self.current and self.current.id == sid:
            return self.current
        d = self.root / sid
        if not (d / "meta.json").exists() or d.parent != self.root:
            raise KeyError(sid)
        return Session(d, json.loads((d / "meta.json").read_text(encoding="utf-8")))

    def _recover(self) -> None:
        """Sessions left 'recording' by a crash or a reboot can still be finished from their chunks."""
        for s in self.sessions(100):
            if s.meta.get("status") in ("recording", "finalizing"):
                s.meta["status"] = "interrupted"
                s.save()
            elif s.meta.get("summary_status") == "running":
                s.meta.update(summary_status="error", summary_error="interrupted (powertools was closed)")
                s.save()

    def cleanup_audio(self) -> None:
        keep = self.settings["meeting_keep_audio_days"] * 86400
        for s in self.sessions(500):
            if s.meta.get("status") == "done" and time.time() - s.meta.get("started", 0) > keep:
                for f in s.folder.glob("*.wav"):
                    f.unlink(missing_ok=True)

    # ------------------------------------------------------------------ recording
    def start(self, title: str = "", event: dict | None = None, auto: bool = False) -> Session:
        with self._lock:
            if self.current:
                raise ValueError("a meeting is already being recorded")
            event = event or {}
            started = time.time()
            sid = datetime.fromtimestamp(started).strftime("%Y%m%d-%H%M%S")
            folder = self.root / sid
            folder.mkdir(parents=True)
            meta = {"title": title or event.get("title") or "Teams call", "status": "recording", "started": started,
                    "seconds": 0, "attendees": event.get("attendees", []), "organizer": event.get("organizer", ""),
                    "invite": event.get("invite", ""), "marks": [], "auto": auto, "muted": []}
            self.current = Session(folder, meta)
            if self.muted and self.settings["meeting_mute_sync"]:
                (folder / "MUTED").touch()
                meta["muted"].append([0.0, None])
            self.current.save()
            boot = (f"import sys, runpy; sys.path.insert(0, {str(ROOT)!r}); "
                    "runpy.run_module('powertools.meetings.worker', run_name='__main__', alter_sys=True)")
            exe = sys.executable.replace("pythonw.exe", "python.exe")
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                self.proc = subprocess.Popen(
                    [exe, "-c", boot, str(folder), self.settings["meeting_mic"], self.settings["meeting_output"]],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, creationflags=flags)
            except OSError as e:
                meta.update(status="done", error=f"the recorder did not start: {e}")
                self.current.save()
                self.current = None
                raise
            threading.Thread(target=self._read_events, args=(self.current, self.proc), daemon=True).start()
            log.info("meeting started: %s", meta["title"])
        self.on_change()
        self.on_event("started", self.current)
        return self.current

    def _read_events(self, session: Session, proc: subprocess.Popen) -> None:
        for line in proc.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            kind = ev.get("event")
            if kind == "level":
                self.levels = {"me": ev.get("me", 0.0), "others": ev.get("others", 0.0)}
            elif kind == "chunk" and not ev.get("silent"):  # silence (muted, nothing played): nothing to transcribe
                self._live(session, ev["track"], ev["path"], float(ev["start"]))
            elif kind == "error":
                session.meta["error"] = ev.get("message", "")
                log.error("recorder: %s", session.meta["error"])
            elif kind == "started":
                session.meta["devices"] = {"mic": ev.get("mic"), "output": ev.get("output")}
            elif kind == "stopped":
                session.meta["seconds"] = ev.get("seconds", 0)
        err = proc.stderr.read() if proc.stderr else ""
        if proc.wait() != 0 and err:
            session.meta["error"] = (session.meta.get("error") or "") + err.strip()[-400:]
            log.error("recorder exited: %s", err.strip()[-400:])
        session.save()
        if self.current is session:  # the recorder died on its own
            self._finish(session)

    def _live(self, session: Session, track: str, path: str, offset: float) -> None:
        def done(r: Result) -> None:
            if r.error:
                log.warning("live chunk failed: %s", r.error)
                return
            session.live.extend({"speaker": track, "start": offset + a, "end": offset + b, "text": t}
                                for a, b, t in r.segments)
            session.save()
            self.on_change()

        s = self.settings
        self.engine.submit(path, done, priority=LIVE, language=s["language"], beam_size=1)

    def set_muted(self, muted: bool) -> None:
        """Mute changed (hotkey, button, Teams): the recorder writes silence for the microphone while muted."""
        self.muted = muted
        with self._lock:
            s = self.current
            if not s:
                return
            spans = s.meta.setdefault("muted", [])
            t = round(time.time() - s.meta["started"], 1)
            if muted and self.settings["meeting_mute_sync"]:
                (s.folder / "MUTED").touch()
                if not spans or spans[-1][1] is not None:
                    spans.append([t, None])
            else:
                (s.folder / "MUTED").unlink(missing_ok=True)
                if spans and spans[-1][1] is None:
                    spans[-1][1] = t
            s.save()
        log.info("me muted: %s", muted)
        self.on_change()

    def toggle_muted(self) -> bool | None:
        """The mute hotkey or button: only while recording (outside a recording Ctrl+Shift+M is just Teams')."""
        if not self.current or not self.settings["meeting_mute_sync"]:
            return None
        self.set_muted(not self.muted)
        return self.muted

    def mark(self, note: str = "") -> dict:
        if not self.current:
            raise ValueError("no meeting is being recorded")
        m = {"t": round(time.time() - self.current.meta["started"], 1), "note": note.strip()}
        self.current.meta["marks"].append(m)
        self.current.save()
        self.on_change()
        return m

    def stop(self) -> Session:
        with self._lock:
            session, proc = self.current, self.proc
            if not session:
                raise ValueError("no meeting is being recorded")
            (session.folder / "STOP").touch()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
        self._finish(session)
        return session

    def _finish(self, session: Session) -> None:
        with self._lock:
            if session.finishing:  # stop() and the event reader may both get here
                return
            session.finishing = True
            if self.current is session:
                self.current, self.proc = None, None
                self.levels = {"me": 0.0, "others": 0.0}
        if not session.meta.get("seconds"):
            session.meta["seconds"] = round(time.time() - session.meta["started"], 1)
        spans = session.meta.get("muted") or []
        if spans and spans[-1][1] is None:
            spans[-1][1] = session.meta["seconds"]
        (session.folder / "MUTED").unlink(missing_ok=True)
        self.muted = False  # the next call starts unmuted (a hotkey toggle cannot know Teams' state)
        self.on_event("stopped", session)
        self.finalize(session)

    # ------------------------------------------------------------------ final pass
    def finalize(self, session: Session) -> None:
        # chunks while recording; after a transcript only the joined me.wav / others.wav are kept ("Transcribe again")
        tracks = {t: sorted(session.folder.glob(f"{t}_*.wav")) or
                  ([session.folder / f"{t}.wav"] if (session.folder / f"{t}.wav").exists() else []) for t in SPEAKERS}
        if not any(tracks.values()):
            session.meta.update(status="done", error=session.meta.get("error") or "no audio was recorded")
            session.save()
            self.on_change()
            return
        model = self.settings["meeting_final_model"]
        if model == "live":
            self._write(session, session.live, "live (turbo)")
            return
        session.meta["status"] = "finalizing"
        session.meta.pop("error", None)  # a new attempt: an old error (e.g. a broken decoder) no longer applies
        session.save()
        self.on_change()
        results: dict[str, list] = {}
        used: dict[str, str] = {}        # the model that really did it

        def done_for(track: str):
            def done(r: Result) -> None:
                results[track] = [{"speaker": track, "start": a, "end": b, "text": t} for a, b, t in r.segments]
                used[track] = r.model or model
                if r.error:
                    session.meta["error"] = f"final pass ({track}): {r.error}"
                if len(results) == len(jobs):
                    segs = [s for v in results.values() for s in v]
                    if session.meta.get("error") and not segs:
                        segs = session.live  # fall back to the live transcript
                    self._write(session, segs, ", ".join(dict.fromkeys(used.values())))
            return done

        jobs = {}
        for track, chunks in tracks.items():
            if chunks:
                full = session.folder / f"{track}.wav"
                if chunks != [full]:
                    concat_wavs(chunks, full)
                jobs[track] = full
        for track, full in jobs.items():
            self.engine.submit(str(full), done_for(track), priority=FINAL, model=model,
                               language=self.settings["language"], beam_size=5)

    def _write(self, session: Session, segments: list[dict], model: str) -> None:
        segments = merge(drop_muted(segments, session.meta.get("muted") or []))
        session.meta["transcript_model"] = model
        session.meta.pop("summary", None)  # a new transcript: the old summary no longer matches it
        (session.folder / "transcript.json").write_text(json.dumps(segments, ensure_ascii=False), encoding="utf-8")
        session.meta["stats"] = speech_stats(segments)
        start = datetime.fromtimestamp(session.meta["started"])
        name = f"{start:%Y-%m-%d-%H%M}_{export.slug(session.meta['title'])}.md"
        path = export.write(export.unique(output_dir(self.settings) / "meetings" / name),
                            meeting_markdown(session.meta, segments))
        session.meta.update(status="done", md=str(path))
        session.save()
        for f in session.folder.glob("*_*.wav"):  # chunks are no longer needed; me.wav/others.wav stay for N days
            f.unlink(missing_ok=True)
        log.info("meeting written: %s", path)
        self.cleanup_audio()             # also in an app that runs for weeks
        self.on_change()
        self.on_event("saved", session)
        if self.llm and self.settings["meeting_summary"] and segments and not self.excluded(session):
            threading.Thread(target=self.summarize, args=(session,), name="meeting-summary", daemon=True).start()

    # ------------------------------------------------------------------ summary
    def excluded(self, session: Session) -> bool:
        """On the "Never read" list: the transcript stays in its file, no model sees it."""
        return Exclusions(self.settings["exclude"]).hit(session.meta.get("title", ""), session.meta.get("organizer", ""),
                                                        *session.meta.get("attendees", []))

    def summarize(self, session: Session) -> None:
        """Summary and key points from the chosen model, written into the Markdown file above the transcript."""
        if not self.llm:
            raise ValueError("no language model")
        if self.excluded(session):
            raise ValueError(EXCLUDED)
        md = Path(session.meta.get("md") or "")
        try:
            segs = json.loads((session.folder / "transcript.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            segs = summary.segments_from_md(md.read_text(encoding="utf-8")) if md.is_file() else []

        def step(text: str) -> None:
            session.meta["summary_status"] = "running"
            session.meta["summary_step"] = text
            self.on_change()

        session.meta.pop("summary_error", None)
        step("waiting for the model")
        session.save()
        try:
            result = summary.summarize(self.llm, session.meta, segs, step, self.me())
        except (LLMError, OSError) as e:
            session.meta.update(summary_status="error", summary_error=str(e)[:300])
            log.warning("meeting summary failed: %s", e)
        else:
            session.meta.update(summary=result, summary_status="done")
            if md.is_file():
                export.write(md, summary.insert(md.read_text(encoding="utf-8"), result))
            log.info("meeting summary written: %s (%.0f s)", md, result["seconds"])
        session.save()
        self.on_change()
        if session.meta["summary_status"] == "done":
            self.on_event("summarized", session)

    def update_file(self, session: Session, event: dict | None) -> dict:
        """Bring an earlier recording up to date: attendees, organizer and (for an untitled "Teams call") the title
        from the calendar event, and the compact transcript layout. The audio is not touched."""
        found = bool(event and (event.get("attendees") or event.get("organizer")))
        if found:
            session.meta["attendees"] = event.get("attendees", [])
            session.meta["organizer"] = event.get("organizer", "")
            if event.get("title") and session.meta.get("title") in ("", "Teams call"):
                session.meta["title"] = event["title"]
            if event.get("invite") and not session.meta.get("invite"):
                session.meta["invite"] = event["invite"]
            session.save()
        md = Path(session.meta.get("md") or "")
        if md.is_file():
            text = md.read_text(encoding="utf-8")
            new = compact(with_calendar(text, session.meta.get("title", ""), session.meta.get("attendees", []),
                                        session.meta.get("organizer", "")) if found else text)
            if new != text:
                export.write(md, new)
        self.on_change()
        return {"id": session.id, "calendar": found, "attendees": len(session.meta.get("attendees") or [])}

    def rename(self, sid: str, title: str) -> None:
        s, title = self.get(sid), " ".join(title.split())[:120]
        if not title:
            raise ValueError("a recording needs a title")
        s.meta["title"] = title
        s.save()
        md = Path(s.meta.get("md") or "")
        if md.is_file():
            files.write_text(md, with_title(files.read_text(md), title))
        self.on_change()

    def delete(self, sid: str, with_file: bool = False) -> None:
        s = self.get(sid)
        if s is self.current:
            raise ValueError("stop the recording first")
        md = Path(s.meta.get("md") or "")
        if with_file and md.is_file() and md.suffix == ".md":
            md.unlink()
        shutil.rmtree(s.folder)
