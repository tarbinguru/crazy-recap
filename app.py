import subprocess
import uuid
from pathlib import Path
from typing import Optional

import edge_tts
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="Crazy Recap API - Developed by Tarbin")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

OUT_DIR = Path("/tmp/crazy_recap_files")
OUT_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/files", StaticFiles(directory=str(OUT_DIR)), name="files")


def fetch_from_url(url: str, target_mp4: Path) -> None:
    cmd = [
        "yt-dlp",
        "--no-playlist",
        "-f",
        "mp4/best[ext=mp4]/best",
        "-o",
        str(target_mp4),
        url,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if res.returncode != 0 or not target_mp4.exists():
        raise RuntimeError(f"URL download failed: {res.stderr[-300:]}")


def build_vf_filter(mirror: bool, blur_bottom: bool, watermark: bool, wm_text: str) -> str:
    filters = []
    if mirror:
        filters.append("hflip")
    if blur_bottom:
        filters.append("boxblur=10:2:enable='gte(y,ih*0.82)'")
    if watermark and wm_text.strip():
        safe_txt = wm_text.replace(":", "\\:").replace("'", "")
        filters.append(
            f"drawtext=text='{safe_txt}':fontcolor=white@0.85:fontsize=20:x=w-tw-20:y=20"
        )
    return ",".join(filters) if filters else "null"


@app.get("/")
def root():
    return {"app": "Crazy Recap", "developer": "Tarbin", "status": "running"}


@app.post("/process")
async def process_endpoint(
    request: Request,
    text: str = Form(...),
    voice: str = Form("my-MM-ThihaNeural"),
    rate: str = Form("+0%"),
    mirror: str = Form("false"),
    blur_bottom: str = Form("false"),
    watermark: str = Form("true"),
    watermark_text: str = Form("Crazy Recap • Developed by Tarbin"),
    video_url: Optional[str] = Form(None),
    video_file: Optional[UploadFile] = File(None),
):
    job_id = str(uuid.uuid4())[:8]
    mp3_file = OUT_DIR / f"{job_id}_voice.mp3"
    mp4_out = OUT_DIR / f"{job_id}_merged.mp4"

    try:
        tts = edge_tts.Communicate(text=text, voice=voice, rate=rate)
        await tts.save(str(mp3_file))

        base = str(request.base_url).rstrip("/")
        audio_url = f"{base}/files/{mp3_file.name}"

        input_mp4: Optional[Path] = None
        if video_file and video_file.filename:
            input_mp4 = OUT_DIR / f"{job_id}_in.mp4"
            input_mp4.write_bytes(await video_file.read())
        elif video_url and video_url.strip():
            input_mp4 = OUT_DIR / f"{job_id}_in.mp4"
            fetch_from_url(video_url.strip(), input_mp4)

        video_url_out: Optional[str] = None
        if input_mp4 and input_mp4.exists():
            vf = build_vf_filter(
                mirror=(mirror.lower() == "true"),
                blur_bottom=(blur_bottom.lower() == "true"),
                watermark=(watermark.lower() == "true"),
                wm_text=watermark_text,
            )

            cmd = [
                "ffmpeg",
                "-y",
                "-i",
                str(input_mp4),
                "-i",
                str(mp3_file),
                "-vf",
                vf,
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "26",
                "-c:a",
                "aac",
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-shortest",
                str(mp4_out),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
            if proc.returncode != 0 or not mp4_out.exists():
                raise RuntimeError(f"FFmpeg failed: {proc.stderr[-350:]}")

            video_url_out = f"{base}/files/{mp4_out.name}"

        return {
            "job_id": job_id,
            "audio_url": audio_url,
            "video_url": video_url_out,
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
