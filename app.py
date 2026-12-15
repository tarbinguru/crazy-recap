import subprocess
import urllib.request
import uuid
from pathlib import Path
from typing import Optional

import edge_tts
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from gtts import gTTS

app = FastAPI(title="Crazy Recap Studio API - Developed by Tarbin")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

OUT_DIR = Path("/tmp/crazy_recap_studio_out")
OUT_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/files", StaticFiles(directory=str(OUT_DIR)), name="files")


def probe_sec(p: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(p)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    try:
        v = float(r.stdout.strip())
        return v if v > 0 else 10.0
    except Exception:
        return 10.0


def fetch_media(url: str, dest: Path, audio_only: bool = False) -> None:
    fmt = "bestaudio/best" if audio_only else "mp4/best[ext=mp4]/best"
    r = subprocess.run(
        ["yt-dlp", "--no-playlist", "-f", fmt, "-o", str(dest), url],
        capture_output=True,
        text=True,
        timeout=180,
    )
    if r.returncode != 0 or not dest.exists():
        raise RuntimeError(f"yt-dlp failed: {r.stderr[-300:]}")


def atempo_filter(factor: float) -> str:
    c = max(0.5, min(2.0, factor))
    return f"atempo={c:.4f}"


async def synth_burmese_mp3(text: str, voice: str, rate: str, dest_mp3: Path) -> None:
    try:
        comm = edge_tts.Communicate(text=text, voice=voice, rate=rate)
        await comm.save(str(dest_mp3))
        if dest_mp3.exists() and dest_mp3.stat().st_size > 0:
            return
    except Exception:
        pass

    gTTS(text=text, lang="my").save(str(dest_mp3))
    if not dest_mp3.exists() or dest_mp3.stat().st_size == 0:
        raise RuntimeError("TTS synthesis failed for both edge-tts and gTTS")


@app.get("/")
def root():
    return {"app": "Crazy Recap Studio", "developer": "Tarbin", "status": "ok"}


@app.post("/dub-sync")
async def dub_sync(
    request: Request,
    mode: str = Form("recap"),
    text: str = Form(...),
    srt_text: str = Form(""),
    voice: str = Form("my-MM-ThihaNeural"),
    rate: str = Form("+0%"),
    mirror: str = Form("false"),
    sync_duration: str = Form("true"),
    video_url: Optional[str] = Form(None),
    video_file: Optional[UploadFile] = File(None),
):
    jid = str(uuid.uuid4())[:8]
    raw_mp3 = OUT_DIR / f"{jid}_raw.mp3"
    sync_mp3 = OUT_DIR / f"{jid}_sync.mp3"
    src_vid = OUT_DIR / f"{jid}_in.mp4"
    srt_path = OUT_DIR / f"{jid}_sub.srt"
    out_vid = OUT_DIR / f"{jid}_out.mp4"

    try:
        await synth_burmese_mp3(text=text, voice=voice, rate=rate, dest_mp3=raw_mp3)

        if video_file and video_file.filename:
            src_vid.write_bytes(await video_file.read())
        elif video_url and video_url.strip():
            fetch_media(video_url.strip(), src_vid, audio_only=False)
        else:
            dur = max(10.0, probe_sec(raw_mp3))
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=0x18181b:s=720x1280:d={dur:.2f}:r=24", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src_vid)],
                capture_output=True,
                text=True,
                timeout=120,
                check=True,
            )

        v_dur = probe_sec(src_vid)
        a_dur = probe_sec(raw_mp3)

        if sync_duration.lower() == "true" and v_dur > 0 and a_dur > 0 and abs((a_dur / v_dur) - 1.0) > 0.04:
            subprocess.run(
                ["ffmpeg", "-y", "-i", str(raw_mp3), "-filter:a", atempo_filter(a_dur / v_dur), str(sync_mp3)],
                capture_output=True,
                text=True,
                timeout=120,
                check=True,
            )
        else:
            sync_mp3 = raw_mp3

        vf_list = []
        if mirror.lower() == "true":
            vf_list.append("hflip")
        if srt_text.strip():
            srt_path.write_text(srt_text.strip(), encoding="utf-8")
            esc = str(srt_path).replace(":", "\\:").replace("'", "\\'")
            vf_list.append(
                f"subtitles='{esc}':force_style='FontName=DejaVu Sans,FontSize=18,PrimaryColour=&H0047E0FF,BackColour=&H80000000,BorderStyle=3,Outline=1'"
            )

        vf = ",".join(vf_list) if vf_list else "null"
        cmd = [
            "ffmpeg", "-y",
            "-i", str(src_vid),
            "-i", str(sync_mp3),
            "-vf", vf,
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
            "-c:a", "aac",
            "-map", "0:v:0", "-map", "1:a:0",
            "-shortest", str(out_vid),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if res.returncode != 0 or not out_vid.exists():
            raise RuntimeError(f"FFmpeg failed: {res.stderr[-300:]}")

        base = str(request.base_url).rstrip("/")
        return {
            "job_id": jid,
            "audio_url": f"{base}/files/{sync_mp3.name}",
            "video_url": f"{base}/files/{out_vid.name}",
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/export-final")
async def export_final(
    request: Request,
    base_video_url: str = Form(...),
    speed: str = Form("1.0"),
    mirror: str = Form("false"),
    blur_on: str = Form("false"),
    blur_size: str = Form("24"),
    blur_x: str = Form("10"),
    blur_y: str = Form("78"),
    wm_text: str = Form("Crazy Recap • Developed by Tarbin"),
    wm_color: str = Form("ffffff"),
    wm_size: str = Form("14"),
    wm_x: str = Form("8"),
    wm_y: str = Form("5"),
    logo_size: str = Form("54"),
    logo_x: str = Form("76"),
    logo_y: str = Form("5"),
    logo_file: Optional[UploadFile] = File(None),
):
    jid = str(uuid.uuid4())[:8]
    in_mp4 = OUT_DIR / f"{jid}_base.mp4"
    out_mp4 = OUT_DIR / f"{jid}_final.mp4"
    logo_path = OUT_DIR / f"{jid}_logo.png"

    try:
        if not base_video_url.strip():
            raise RuntimeError("Base video URL missing")
        urllib.request.urlretrieve(base_video_url.strip(), str(in_mp4))

        spd = max(0.5, min(2.0, float(speed)))
        filters = [f"setpts={(1.0 / spd):.4f}*PTS"]
        if mirror.lower() == "true":
            filters.append("hflip")

        if blur_on.lower() == "true":
            bx = float(blur_x) / 100.0
            by = float(blur_y) / 100.0
            bw = float(blur_size) / 100.0
            bh = max(0.08, bw * 0.55)
            filters.append(
                f"boxblur=10:2:enable='between(x,iw*{bx:.3f},iw*{(bx+bw):.3f})*between(y,ih*{by:.3f},ih*{(by+bh):.3f})'"
            )

        if wm_text.strip():
            safe_wm = wm_text.replace(":", "\\:").replace("'", "")
            wx = float(wm_x) / 100.0
            wy = float(wm_y) / 100.0
            wsz = int(float(wm_size) * 1.4)
            filters.append(
                f"drawtext=text='{safe_wm}':fontcolor=0x{wm_color}@0.92:fontsize={wsz}:x=iw*{wx:.3f}:y=ih*{wy:.3f}"
            )

        cmd = ["ffmpeg", "-y", "-i", str(in_mp4)]
        has_logo = False
        if logo_file and logo_file.filename:
            logo_path.write_bytes(await logo_file.read())
            cmd.extend(["-i", str(logo_path)])
            has_logo = True

        if has_logo:
            lsz = int(float(logo_size) * 1.5)
            lx = float(logo_x) / 100.0
            ly = float(logo_y) / 100.0
            fc = (
                f"[0:v]{','.join(filters)}[vbase];"
                f"[1:v]scale={lsz}:{lsz}[vlogo];"
                f"[vbase][vlogo]overlay=W*{lx:.3f}:H*{ly:.3f}[vout]"
            )
            cmd.extend(["-filter_complex", fc, "-map", "[vout]", "-map", "0:a?"])
        else:
            cmd.extend(["-vf", ",".join(filters), "-map", "0:v", "-map", "0:a?"])

        if abs(spd - 1.0) > 0.01:
            cmd.extend(["-filter:a", atempo_filter(spd)])

        cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-c:a", "aac", str(out_mp4)])
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if res.returncode != 0 or not out_mp4.exists():
            raise RuntimeError(f"Export failed: {res.stderr[-300:]}")

        base = str(request.base_url).rstrip("/")
        return {"job_id": jid, "video_url": f"{base}/files/{out_mp4.name}"}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/download-media")
async def download_media(
    request: Request,
    video_url: str = Form(...),
    mode: str = Form("video"),
):
    jid = str(uuid.uuid4())[:8]
    ext = "mp3" if mode == "audio" else "mp4"
    out_file = OUT_DIR / f"{jid}_dl.{ext}"
    try:
        fetch_media(video_url.strip(), out_file, audio_only=(mode == "audio"))
        base = str(request.base_url).rstrip("/")
        return {"file_url": f"{base}/files/{out_file.name}"}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
