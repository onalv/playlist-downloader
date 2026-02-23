import asyncio
import json
import os
import shutil
import tempfile
import uuid
import zipfile
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI()

# Store job status
jobs: dict = {}

class PlaylistRequest(BaseModel):
    url: str

@app.get("/", response_class=HTMLResponse)
async def index():
    return Path("static/index.html").read_text()

@app.post("/api/download")
async def start_download(req: PlaylistRequest):
    url = req.url.strip()
    if not url:
        raise HTTPException(400, "URL is required")
    
    job_id = str(uuid.uuid4())
    jobs[job_id] = {"status": "starting", "progress": [], "total": 0, "done": 0, "error": None, "zip_path": None}
    
    asyncio.create_task(process_playlist(job_id, url))
    return {"job_id": job_id}

@app.get("/api/status/{job_id}")
async def get_status(job_id: str):
    if job_id not in jobs:
        raise HTTPException(404, "Job not found")
    return jobs[job_id]

@app.get("/api/download/{job_id}")
async def download_zip(job_id: str):
    if job_id not in jobs:
        raise HTTPException(404, "Job not found")
    job = jobs[job_id]
    if job["status"] != "complete" or not job["zip_path"]:
        raise HTTPException(400, "Download not ready")
    return FileResponse(job["zip_path"], filename="playlist.zip", media_type="application/zip")

async def process_playlist(job_id: str, url: str):
    job = jobs[job_id]
    tmp_dir = tempfile.mkdtemp(prefix="playlist_")
    
    try:
        is_spotify = "spotify.com" in url or "open.spotify" in url
        
        if is_spotify:
            await download_spotify(job_id, url, tmp_dir)
        else:
            await download_youtube(job_id, url, tmp_dir)
        
        # Find all mp3 files
        mp3s = sorted(Path(tmp_dir).rglob("*.mp3"))
        
        if not mp3s:
            job["status"] = "error"
            job["error"] = "No MP3 files were downloaded. Check the playlist URL."
            return
        
        # Create zip
        zip_path = os.path.join(tmp_dir, "playlist.zip")
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
            for i, mp3 in enumerate(mp3s):
                arcname = mp3.name
                zf.write(mp3, arcname)
        
        job["zip_path"] = zip_path
        job["status"] = "complete"
        job["progress"].append("✅ ZIP ready for download!")
        
    except Exception as e:
        job["status"] = "error"
        job["error"] = str(e)

async def download_youtube(job_id: str, url: str, tmp_dir: str):
    job = jobs[job_id]
    job["status"] = "fetching"
    job["progress"].append("🔍 Fetching playlist info...")
    
    # First get playlist info
    proc = await asyncio.create_subprocess_exec(
        "yt-dlp", "--flat-playlist", "--dump-json", url,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    stdout, stderr = await proc.communicate()
    
    if proc.returncode != 0:
        job["status"] = "error"
        job["error"] = f"Failed to fetch playlist: {stderr.decode()[:500]}"
        return
    
    lines = [l for l in stdout.decode().strip().split("\n") if l.strip()]
    total = min(len(lines), 100)
    job["total"] = total
    job["progress"].append(f"📋 Found {len(lines)} tracks" + (f" (limiting to {total})" if len(lines) > 100 else ""))
    job["status"] = "downloading"
    
    # Download with yt-dlp - use simple numeric names to avoid special char issues
    proc = await asyncio.create_subprocess_exec(
        "yt-dlp",
        "--extract-audio", "--audio-format", "mp3", "--audio-quality", "192K",
        "--output", os.path.join(tmp_dir, "%(playlist_index|00)s - %(title)s.%(ext)s"),
        "--playlist-items", f"1:{total}",
        "--no-overwrites",
        "--progress", "--newline",
        url,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    
    while True:
        line = await proc.stdout.readline()
        if not line:
            break
        text = line.decode().strip()
        if "[download] Downloading item" in text or "[download] Destination:" in text or "[ExtractAudio]" in text:
            job["done"] = len(list(Path(tmp_dir).rglob("*.mp3")))
            job["progress"].append(f"🎵 {text[:100]}")
            if len(job["progress"]) > 50:
                job["progress"] = job["progress"][-30:]
        elif "ERROR" in text:
            job["progress"].append(f"⚠️ {text[:150]}")
    
    await proc.wait()
    job["done"] = len(list(Path(tmp_dir).rglob("*.mp3")))

async def download_spotify(job_id: str, url: str, tmp_dir: str):
    job = jobs[job_id]
    job["status"] = "fetching"
    job["progress"].append("🔍 Fetching Spotify playlist tracks...")
    
    # Scrape track info from Spotify's embed/oembed endpoint
    import re
    import urllib.request
    import urllib.parse
    
    # Extract playlist ID
    m = re.search(r'playlist[/:]([a-zA-Z0-9]+)', url)
    if not m:
        job["status"] = "error"
        job["error"] = "Invalid Spotify playlist URL"
        return
    
    playlist_id = m.group(1)
    
    # Use Spotify's embed page to get track list (no auth needed)
    embed_url = f"https://open.spotify.com/embed/playlist/{playlist_id}"
    try:
        req = urllib.request.Request(embed_url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=15)
        html = resp.read().decode()
    except Exception as e:
        job["status"] = "error"
        job["error"] = f"Couldn't access Spotify playlist: {e}"
        return
    
    # Extract track info from the embed HTML (it has JSON data)
    tracks = []
    # Look for the resource JSON in the embed page
    resource_match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.DOTALL)
    if resource_match:
        try:
            next_data = json.loads(resource_match.group(1))
            # Navigate to track list
            entity = next_data.get("props", {}).get("pageProps", {})
            state = entity.get("state", {}).get("data", {}).get("entity", {})
            track_list = state.get("trackList", [])
            for t in track_list[:100]:
                title = t.get("title", "")
                artist = t.get("subtitle", "")
                if title:
                    tracks.append({"query": f"{artist} - {title}", "artist": artist, "name": title})
        except:
            pass
    
    # Fallback: try regex for track titles from HTML
    if not tracks:
        # Try to find track titles in meta tags or structured data
        title_matches = re.findall(r'"name"\s*:\s*"([^"]+)".*?"artists".*?"name"\s*:\s*"([^"]+)"', html)
        for name, artist in title_matches[:100]:
            tracks.append({"query": f"{artist} - {name}", "artist": artist, "name": name})
    
    if not tracks:
        job["status"] = "error"
        job["error"] = "Couldn't extract tracks from Spotify playlist. Spotify may have changed their page format. Try finding the same playlist on YouTube and paste that link instead."
        return
    
    total = len(tracks)
    job["total"] = total
    job["progress"].append(f"📋 Found {total} tracks! Downloading from YouTube...")
    job["status"] = "downloading"
    
    for i, track in enumerate(tracks):
        query = track["query"]
        # Use a simple numeric filename to avoid all special char issues
        out_template = os.path.join(tmp_dir, f"{i+1:02d}.%(ext)s")
        job["progress"].append(f"🎵 [{i+1}/{total}] {query[:80]}")
        
        dl_proc = await asyncio.create_subprocess_exec(
            "yt-dlp", "--extract-audio", "--audio-format", "mp3", "--audio-quality", "192K",
            "--output", out_template,
            "--default-search", "ytsearch",
            "--no-playlist",
            query,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
        out, _ = await dl_proc.communicate()
        
        # Rename the file to a nice name after download
        safe_artist = re.sub(r'[^\w\s\-\.]', '', track['artist']).strip()[:50]
        safe_name = re.sub(r'[^\w\s\-\.]', '', track['name']).strip()[:50]
        expected = os.path.join(tmp_dir, f"{i+1:02d}.mp3")
        nice_name = os.path.join(tmp_dir, f"{i+1:02d} - {safe_artist} - {safe_name}.mp3")
        if os.path.exists(expected):
            os.rename(expected, nice_name)
        else:
            # Log the error for debugging
            output_text = out.decode()[-200:] if out else "no output"
            job["progress"].append(f"⚠️ Failed: {output_text}")
        
        job["done"] = len(list(Path(tmp_dir).rglob("*.mp3")))
        if len(job["progress"]) > 50:
            job["progress"] = job["progress"][-30:]

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8888)
