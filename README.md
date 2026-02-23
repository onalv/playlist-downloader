# 🎵 Playlist → MP3 ZIP Downloader

Paste a YouTube or Spotify playlist URL, get all MP3s in a ZIP file.

## Setup

```bash
# 1. Clone
git clone https://github.com/onalv/playlist-downloader.git
cd playlist-downloader

# 2. Install ffmpeg (if not already installed)
# Mac: brew install ffmpeg
# Ubuntu: sudo apt install ffmpeg
# Windows: download from ffmpeg.org

# 3. Create venv & install deps
python3 -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt

# 4. Run
python app.py
```

Open `http://localhost:8888` in your browser, paste a playlist URL, and download your ZIP! 🎶

## Supported
- YouTube playlists (up to 100 tracks)
- Spotify playlists (extracts track names → downloads from YouTube)

## Requirements
- Python 3.10+
- ffmpeg
