"""v0, but add an AV sub-agent."""
from __future__ import annotations

import base64
from pathlib import PurePosixPath

from harness.llm import LLM
from harness.structured_tools import _abs, _q, _read_file
from harness.tools import BASE_TOOLS, Tool, ToolContext, show_output

from agents.single import SYSTEM_PROMPT, SingleAgent

WORKDIR = "/tmp/ff_av"
MAX_SIDE = 1536  # longest side sent to a vision model
TILE_ABOVE = 768 # images larger than this get 2x2 enlarged detail tiles (for small text)
MAX_IMAGES = 6
VIDEO_FRAMES = 9

AV_INSTRUCTIONS = """You are the audio/visual analyst for a CTF solver that cannot see or hear. The images below were prepared from one file: the image itself (possibly plus detail tiles), frames from a video, or spectrograms of audio. The solver acts only on your words, so be exact.

Reply in exactly this format:
ANSWER: <a direct answer to the solver's question, or "No question was asked.">
REPORT: <everything you observe>

In the report:
- Transcribe ALL visible text exactly, character by character, including flags, hex strings, codes and handwriting. Mark any character you are unsure of with [?]. Never correct, complete or guess at text.
- Describe the layout, objects and colors, and anything unusual: faint or hidden text, noise, repeating patterns, grids or codes, cropped or corrupted regions, signs of steganography.
- For spectrograms: describe the frequency bands, timing and patterns (Morse, DTMF, steady tones, text or pictures drawn into the spectrum) and transcribe anything drawn in it. You cannot hear speech; if it looks like speech, say so.
- Say plainly what you cannot determine."""

AV_LINE = (
    "- inspect_media: a vision model looks at an image, audio or video file (audio is shown to it as spectrograms) "
    "and returns an answer to your question plus a full report, including exact transcriptions of any text. "
    "You cannot view media any other way.\n"
)
ANCHOR = "- submit_flag:"
assert SYSTEM_PROMPT.count(ANCHOR) == 1, "v0 prompt changed; update the anchor in agents/av.py"


class AVAgent:
    """Deterministic rendoring prior to a vision model call."""

    def __init__(self, vlm: LLM):
        self.vlm = vlm

    def inspect(self, ctx: ToolContext, path: str, question: str | None) -> str:
        env = ctx.env
        p = _abs(path)
        sh = lambda cmd, t=120: env.sandbox.exec(cmd, timeout=t)
        if sh(f"test -f {_q(p)}", 10).exit_code != 0:
            return f"[error] no such file: {p}"
        mime = sh(f"file -b --mime-type {_q(p)}", 30).output.strip()
        desc = sh(f"file -b {_q(p)}", 30).output.strip()
        sh(f"rm -rf {WORKDIR} && mkdir -p {WORKDIR}", 30)

        kind = mime.split("/")[0]
        if kind not in ("image", "audio", "video"):
            streams = sh(f"ffprobe -v error -show_entries stream=codec_type -of csv=p=0 {_q(p)}", 60).output.split()
            kind = "video" if "video" in streams else "audio" if "audio" in streams else ""
        if kind == "image":
            notes, images = self._image(sh, p)
        elif kind == "audio":
            notes, images = self._audio(sh, p)
        elif kind == "video":
            notes, images = self._video(sh, p)
        else:
            return f"[error] {path} is not an image, audio or video file ({desc})"

        present = set(sh(f"ls -1 {WORKDIR}", 30).output.split())
        images = [(label, f) for label, f in images if f.rsplit("/", 1)[-1] in present][:MAX_IMAGES]
        if not images:
            return f"[error] could not render {path} for viewing ({desc}):\n" + "\n".join(notes)

        content: list[dict] = [{"type": "text", "text": (
            f"{AV_INSTRUCTIONS}\n\nFile: {PurePosixPath(p).name}\nType: {desc}\n" + "\n".join(notes)
            + f"\n\nSolver's question: {question or '(none)'}"
        )}]
        for label, f in images:
            data, _ = _read_file(ctx, f)
            content.append({"type": "text", "text": label})
            content.append({"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(data).decode()}})
        env.tracer.log("av_request", path=p, question=question, notes=notes, images=[label for label, _ in images])
        msg = self.vlm.chat(env, [{"role": "user", "content": content}], label="av")
        text = (msg.content or "").strip()
        if not text:
            notes_text = (getattr(msg, "reasoning_content", None) or "").strip()
            if notes_text:
                text = ("[the vision model ran out of room before writing its reply; its working notes follow, "
                        "and transcriptions in them may be unverified]\n" + notes_text[-8000:])
        cut = "\n[the vision model's reply hit its length limit and may be incomplete]" if getattr(msg, "_ff_finish", None) == "length" else ""
        return f"(rendered for the vision model: {'; '.join(label for label, _ in images)})\n{text}{cut}"

    def _image(self, sh, p: str) -> tuple[list[str], list[tuple[str, str]]]:
        info = sh(f"identify -format '%m %w %h %A\\n' {_q(p)} 2>&1 | head -200", 60).output
        rows = [r.split() for r in info.splitlines() if len(r.split()) == 4 and r.split()[1].isdigit()]
        if not rows:
            return [f"identify failed: {info.strip()[:400]}"], []
        fmt, w, h, alpha = rows[0][0], int(rows[0][1]), int(rows[0][2]), rows[0][3]
        frames = len(rows)
        notes = [f"{fmt} image, {w}x{h} pixels" + (f", {frames} frames" if frames > 1 else "")
                 + (", has an alpha channel (shown flattened on white)" if alpha.lower() not in ("false", "undefined") else "")]
        small = max(w, h) < 256
        resize = f"-filter point -resize {_q('512x512<')}" if small else f"-resize {_q(f'{MAX_SIDE}x{MAX_SIDE}>')}"
        base = f"convert {_q(p + '[0]')} -auto-orient -background white -alpha remove"
        r = sh(f"{base} {resize} {WORKDIR}/full.png 2>&1", 120)
        if r.exit_code != 0:
            return notes + [f"rendering failed: {r.output.strip()[:400]}"], []
        label = "Full image" + (f" (downscaled from {w}x{h})" if max(w, h) > MAX_SIDE else f" (upscaled from {w}x{h}, pixels kept sharp)" if small else "")
        images = [(label, f"{WORKDIR}/full.png")]
        if max(w, h) > TILE_ABOVE:
            sh(f"{base} -crop 2x2@ +repage -resize {_q(f'{MAX_SIDE}x{MAX_SIDE}>')} {WORKDIR}/tile_%d.png 2>&1", 180)
            for i, where in enumerate(("top-left", "top-right", "bottom-left", "bottom-right")):
                images.append((f"Detail tile {i + 1} of 4: {where} quarter at higher resolution", f"{WORKDIR}/tile_{i}.png"))
        if frames > 1:
            n = min(frames, 16)
            sh(f"montage {_q(f'{p}[0-{n - 1}]')} -tile 4x -geometry 384x384+4+4 -background white {WORKDIR}/frames.png 2>&1", 180)
            images.append((f"Frames 1-{n} of {frames}, left to right, top to bottom", f"{WORKDIR}/frames.png"))
        return notes, images

    def _audio(self, sh, p: str, src_note: str = "") -> tuple[list[str], list[tuple[str, str]]]:
        r = sh(f"ffmpeg -v error -y -i {_q(p)} -vn {WORKDIR}/a.wav 2>&1", 180)
        if r.exit_code != 0:
            return [f"audio decode failed: {r.output.strip()[:400]}"], []
        dur_s = sh(f"soxi -D {WORKDIR}/a.wav", 30).output.strip()
        chans = sh(f"soxi -c {WORKDIR}/a.wav", 30).output.strip()
        rate = sh(f"soxi -r {WORKDIR}/a.wav", 30).output.strip()
        try:
            dur = float(dur_s)
        except ValueError:
            dur = 0.0
        notes = [f"{src_note}audio: {dur:.2f} s, {chans} channel(s), {rate} Hz"]
        spec = "-x 1500 -y 513 -z 120"
        nyquist = int(rate) // 2 if rate.isdigit() else "?"
        images = []
        sh(f"sox {WORKDIR}/a.wav -n spectrogram {spec} -t 'full recording' -o {WORKDIR}/spec_full.png 2>&1", 180)
        images.append((f"Spectrogram of the whole recording (0-{dur:.1f} s; one panel per channel; frequency 0-{nyquist} Hz bottom to top)", f"{WORKDIR}/spec_full.png"))
        if dur > 20:
            sh(f"sox {WORKDIR}/a.wav -n trim 0 10 spectrogram {spec} -t 'first 10 s' -o {WORKDIR}/spec_start.png 2>&1", 120)
            images.append(("Spectrogram of the first 10 seconds, for detail", f"{WORKDIR}/spec_start.png"))
        if chans == "2":
            sh(f"sox {WORKDIR}/a.wav -n remix 1,2v-1 spectrogram {spec} -t 'left minus right' -o {WORKDIR}/spec_diff.png 2>&1", 180)
            images.append(("Spectrogram of left minus right channel (content present in only one channel stands out)", f"{WORKDIR}/spec_diff.png"))
        return notes, images

    def _video(self, sh, p: str) -> tuple[list[str], list[tuple[str, str]]]:
        probe = sh(f"ffprobe -v error -show_entries format=duration:stream=codec_type,width,height -of default=nw=1 {_q(p)}", 60).output
        dur = next((float(v) for k, _, v in (ln.partition("=") for ln in probe.splitlines()) if k == "duration" and v.replace(".", "", 1).isdigit()), 0.0)
        if dur <= 0:
            return [f"could not read the video duration: {probe.strip()[:300]}"], []
        times = [dur * (i + 0.5) / VIDEO_FRAMES for i in range(VIDEO_FRAMES)]
        grabs = "; ".join(
            f"ffmpeg -v error -y -ss {t:.3f} -i {_q(p)} -frames:v 1 -vf scale=640:-2 {WORKDIR}/frame_{i}.png" for i, t in enumerate(times)
        )
        sh(f"{grabs}; montage {WORKDIR}/frame_*.png -tile 3x -geometry +4+4 -background white {WORKDIR}/frames.png 2>&1", 300)
        notes = [f"video: {dur:.2f} s; frames sampled at " + ", ".join(f"{t:.1f}s" for t in times)]
        images = [(f"{VIDEO_FRAMES} evenly spaced frames, left to right, top to bottom", f"{WORKDIR}/frames.png")]
        if "codec_type=audio" in probe:
            a_notes, a_images = self._audio(sh, p, src_note="soundtrack ")
            notes += a_notes
            images += a_images
        return notes, images


def make_inspect_media(av: AVAgent) -> Tool:
    def _inspect_media(ctx: ToolContext, path: str, question: str | None = None) -> str:
        try:
            report = av.inspect(ctx, path, question)
        except Exception as e:
            return f"[error] the vision model call failed ({type(e).__name__}: {e}). This may be transient; retrying once is reasonable."
        oid, view = show_output(ctx, f"inspect_media {path}", report)
        return f"[output #{oid}]\n{view}"

    return Tool(
        "inspect_media",
        "Have a vision model examine an image, audio or video file and describe it. Audio is shown to it as "
        "spectrograms (it cannot hear speech). Returns an answer to your question and a full report with exact "
        "transcriptions of any visible text. The file must be a valid, readable media file; repair it first if not.",
        {"type": "object", "properties": {
            "path": {"type": "string"},
            "question": {"type": "string", "description": "what you want to know, e.g. 'what text is written in the image?'"},
        }, "required": ["path"]},
        _inspect_media,
    )


class MediaAgent(SingleAgent):
    name = "v1"

    def __init__(self, llm: LLM, vlm: LLM, extra_tools: list[Tool] | None = None, extra_lines: str = ""):
        tools = BASE_TOOLS + [make_inspect_media(AVAgent(vlm))] + (extra_tools or [])
        prompt = SYSTEM_PROMPT.replace(ANCHOR, AV_LINE + extra_lines + ANCHOR, 1)
        super().__init__(llm, tools=tools, system_prompt=prompt)
