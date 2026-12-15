import subprocess
import uuid
from pathlib import Path
from typing import Optional

import edge_tts
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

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
    video_url: Optional[str] = Form(None),
    video_file: Optional[UploadFile] = File(None),
):
    jid = str(uuid.uuid4())[:8]
    mp3_path = OUT_DIR / f"{jid}_voice.mp3"
    src_vid = OUT_DIR / f"{jid}_in.mp4"
    srt_path = OUT_DIR / f"{jid}_sub.srt"
    out_vid = OUT_DIR / f"{jid}_out.mp4"

    try:
        comm = edge_tts.Communicate(text=text, voice=voice, rate=rate)
        await comm.save(str(mp3_path))

        base = str(request.base_url).rstrip("/")
        audio_url = f"{base}/files/{mp3_path.name}"

        if video_file and video_file.filename:
            src_vid.write_bytes(await video_file.read())
        elif video_url and video_url.strip():
            fetch_media(video_url.strip(), src_vid, audio_only=False)
        else:
            dur = max(10.0, probe_sec(mp3_path))
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=0x1e293b:s=720x1280:d={dur:.2f}:r=24", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src_vid)],
                capture_output=True,
                text=True,
                timeout=120,
                check=True,
            )

        vf_list = []
        if srt_text.strip():
            srt_path.write_text(srt_text.strip(), encoding="utf-8")
            esc = str(srt_path).replace(":", "\\:").replace("'", "\\'")
            vf_list.append(f"subtitles='{esc}':force_style='FontName=DejaVu Sans,FontSize=18,PrimaryColour=&H0047E0FF'")

        vf = ",".join(vf_list) if vf_list else "null"
        cmd = [
            "ffmpeg", "-y",
            "-i", str(src_vid),
            "-i", str(mp3_path),
            "-vf", vf,
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
            "-c:a", "aac",
            "-map", "0:v:0", "-map", "1:a:0",
            "-shortest", str(out_vid),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if res.returncode != 0 or not out_vid.exists():
            raise RuntimeError(f"FFmpeg failed: {res.stderr[-300:]}")

        return {"job_id": jid, "audio_url": audio_url, "video_url": f"{base}/files/{out_vid.name}"}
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
