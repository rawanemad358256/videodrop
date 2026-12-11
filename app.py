"""VideoDrop — a small video downloader web app (single-file build).

UI is inlined below so the app needs no templates/ or static/ folders.
"""
import base64
import ipaddress
import os
import shutil
import socket
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urljoin, urlparse

import yt_dlp
from flask import Flask, Response, abort, jsonify, request, send_file

BASE_DIR = Path(__file__).resolve().parent
DOWNLOAD_ROOT = Path(os.environ.get("DOWNLOAD_DIR", "/tmp/videodrop-files"))
DOWNLOAD_ROOT.mkdir(parents=True, exist_ok=True)

JOB_TTL = int(os.environ.get("JOB_TTL_SECONDS", 1800))
JOB_TIMEOUT = int(os.environ.get("JOB_TIMEOUT_SECONDS", 600))
MAX_CONCURRENT = int(os.environ.get("MAX_CONCURRENT", 2))
MAX_PER_CLIENT = int(os.environ.get("MAX_ACTIVE_PER_CLIENT", 2))
MAX_DURATION = int(os.environ.get("MAX_DURATION_SECONDS", 3600))
MAX_FILESIZE = int(float(os.environ.get("MAX_FILESIZE_MB", 300)) * 1024 * 1024)
APP_PASSWORD = os.environ.get("APP_PASSWORD", "").strip()

# Only these platforms are accepted. Anything else is refused before any request is made.
ALLOWED_HOSTS = {
    "youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be",
    "youtube-nocookie.com",
    "tiktok.com", "instagram.com",
    "facebook.com", "fb.watch",
    "x.com", "twitter.com",
}
ALLOWED_HOSTS |= {h.strip().lower().lstrip(".")
                  for h in os.environ.get("EXTRA_ALLOWED_HOSTS", "").split(",") if h.strip()}

UNSUPPORTED = "This site isn't supported. Try a link from YouTube, TikTok, Instagram, Facebook or X."
ACTIVE_STATES = ("queued", "starting", "downloading", "processing")
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
MAX_REDIRECTS = 5
INTERSTITIAL_HOSTS = (
    "consent.youtube.com", "consent.google.com",
    "accounts.google.com", "accounts.youtube.com",
)

app = Flask(__name__)

INDEX_HTML = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#f7f7fb">
<meta name="description" content="Paste a video link and save the file to your phone. Works with YouTube, TikTok, Instagram, Facebook and more.">
<title>VideoDrop — download videos from any app</title>
<style>
:root{
  --bg:#f6f6fb;
  --card:#ffffff;
  --ink:#141625;
  --muted:#6b7085;
  --line:#e7e7f0;
  --accent:#6c5ce7;
  --accent2:#a55eea;
  --ok:#12a150;
  --err:#d92d20;
  --shadow:0 10px 30px rgba(28,24,72,.08);
  --radius:20px;
}
@media (prefers-color-scheme: dark){
  :root{
    --bg:#0f1020;
    --card:#181a2e;
    --ink:#f2f2fa;
    --muted:#9ea1bb;
    --line:#2a2c45;
    --shadow:0 10px 30px rgba(0,0,0,.35);
  }
}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{
  background:var(--bg);
  color:var(--ink);
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
  font-size:16px;
  line-height:1.6;
  -webkit-text-size-adjust:100%;
  padding:calc(18px + env(safe-area-inset-top)) 16px calc(28px + env(safe-area-inset-bottom));
}
.wrap{max-width:520px;margin:0 auto;display:flex;flex-direction:column;gap:14px}

.brand{display:flex;align-items:center;gap:12px;padding:6px 4px 2px}
.logo{
  width:44px;height:44px;flex:0 0 44px;border-radius:14px;
  display:grid;place-items:center;color:#fff;
  background:linear-gradient(135deg,var(--accent),var(--accent2));
  box-shadow:0 8px 18px rgba(108,92,231,.35);
}
.brand h1{margin:0;font-size:22px;font-weight:800;letter-spacing:-.2px}
.brand p{margin:0;color:var(--muted);font-size:13.5px}

.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:18px}
label,.field-label{display:block;font-size:13.5px;font-weight:700;color:var(--muted);margin:0 2px 8px}
.field-label{margin-top:16px}

.input-row{display:flex;gap:8px}
input[type=url]{
  flex:1 1 auto;min-width:0;height:52px;padding:0 14px;font-size:15px;
  color:var(--ink);background:var(--bg);border:1.5px solid var(--line);
  border-radius:14px;outline:none;transition:border-color .15s, box-shadow .15s;
}
input[type=url]::placeholder{color:#9b9fb5}
input[type=url]:focus{border-color:var(--accent);box-shadow:0 0 0 4px rgba(108,92,231,.12)}
.ghost{
  flex:0 0 auto;height:52px;padding:0 16px;border-radius:14px;cursor:pointer;
  background:transparent;border:1.5px solid var(--line);color:var(--ink);
  font-size:14.5px;font-weight:700;font-family:inherit;
}
.ghost:active{transform:scale(.97)}

.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{
  font-family:inherit;font-size:14px;font-weight:600;cursor:pointer;
  padding:9px 14px;border-radius:999px;border:1.5px solid var(--line);
  background:transparent;color:var(--ink);
}
.chip.is-active{background:rgba(108,92,231,.12);border-color:var(--accent);color:var(--accent)}
@media (prefers-color-scheme: dark){.chip.is-active{color:#c9c2ff}}

.cta{
  display:flex;align-items:center;justify-content:center;gap:8px;
  width:100%;height:56px;margin-top:18px;border:0;border-radius:16px;cursor:pointer;
  font-family:inherit;font-size:17px;font-weight:800;color:#fff;text-decoration:none;
  background:linear-gradient(135deg,var(--accent),var(--accent2));
  box-shadow:0 10px 22px rgba(108,92,231,.32);
}
.cta:active{transform:scale(.99)}
.cta[disabled]{opacity:.65;cursor:default;box-shadow:none}
.cta.done{background:linear-gradient(135deg,#0f9d58,#12a150);box-shadow:0 10px 22px rgba(18,161,80,.3);margin-top:14px}

.result-head{display:flex;gap:12px;align-items:center}
.thumb{
  flex:0 0 76px;width:76px;height:56px;border-radius:12px;overflow:hidden;
  background:linear-gradient(135deg,rgba(108,92,231,.18),rgba(165,94,234,.18));
  display:grid;place-items:center;color:var(--accent);font-size:12px;font-weight:700;
}
.thumb img{width:100%;height:100%;object-fit:cover;display:block}
.result-meta{min-width:0}
.rtitle{margin:0;font-size:15px;font-weight:700;line-height:1.45;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.muted{margin:2px 0 0;color:var(--muted);font-size:13px}
.status{margin-top:8px}
.bar{height:8px;border-radius:999px;background:var(--line);overflow:hidden;margin-top:14px}
.bar span{display:block;height:100%;width:0%;border-radius:999px;background:linear-gradient(90deg,var(--accent),var(--accent2));transition:width .3s ease}

.note{
  margin:8px 0 0;padding:9px 11px;border-radius:12px;font-size:13px;font-weight:600;
  color:#8a4b00;background:rgba(255,171,64,.14);border:1px solid rgba(255,171,64,.38);
}
@media (prefers-color-scheme: dark){.note{color:#ffcf8a}}

.error{
  margin:0;padding:14px 16px;border-radius:16px;font-size:14.5px;font-weight:600;
  color:var(--err);background:rgba(217,45,32,.08);border:1px solid rgba(217,45,32,.2);
}

.sites .field-label{margin-top:4px}
.pills{display:flex;flex-wrap:wrap;gap:7px}
.pills span{font-size:13px;font-weight:600;color:var(--muted);background:var(--card);border:1px solid var(--line);border-radius:999px;padding:5px 11px}

footer{margin-top:4px;text-align:center;color:var(--muted);font-size:12.5px;line-height:1.8}
footer p{margin:0}
footer .credit{margin-top:10px;font-size:12px;color:var(--muted);opacity:.85}

</style>
</head>
<body>
<main class="wrap">

  <header class="brand">
    <span class="logo" aria-hidden="true">
      <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11"/><path d="m7 11 5 5 5-5"/><path d="M5 20h14"/></svg>
    </span>
    <div>
      <h1>VideoDrop</h1>
      <p>Save any video to your phone</p>
    </div>
  </header>

  <section class="card">
    <form id="form" novalidate>
      <label for="url">Video link</label>
      <div class="input-row">
        <input id="url" name="url" type="url" inputmode="url"
               autocomplete="off" autocapitalize="off" spellcheck="false"
               placeholder="https://youtube.com/watch?v=..." required>
        <button type="button" id="paste" class="ghost">Paste</button>
      </div>

      <p class="field-label">Quality</p>
      <div class="chips" id="chips" role="radiogroup" aria-label="Quality">
        <button type="button" class="chip is-active" data-q="best" role="radio" aria-checked="true">Best</button>
        <button type="button" class="chip" data-q="1080" role="radio" aria-checked="false">1080p</button>
        <button type="button" class="chip" data-q="720" role="radio" aria-checked="false">720p</button>
        <button type="button" class="chip" data-q="480" role="radio" aria-checked="false">480p</button>
        <button type="button" class="chip" data-q="audio" role="radio" aria-checked="false">Audio only (MP3)</button>
      </div>

      <button id="submit" class="cta" type="submit">Download video</button>
    </form>
  </section>

  <section id="result" class="card result" hidden aria-live="polite">
    <div class="result-head">
      <div class="thumb" id="thumbbox"><span>Video</span></div>
      <div class="result-meta">
        <p id="rtitle" class="rtitle">Preparing…</p>
        <p id="rsub" class="muted"></p>
      </div>
    </div>
    <div class="bar" id="bar"><span id="barfill"></span></div>
    <p id="status" class="muted status">Getting the link…</p>
    <p id="note" class="note" hidden></p>
    <a id="dl" class="cta done" hidden download>Save video to phone</a>
  </section>

  <p id="error" class="error" hidden></p>

  <section class="sites">
    <p class="field-label">Works with</p>
    <div class="pills">
      <span>YouTube</span><span>TikTok</span><span>Instagram</span>
      <span>Facebook</span><span>X</span>
    </div>
  </section>

  <footer>
    <p>Files are deleted automatically, so save the video right away.<br>
    Some links can't be downloaded.</p>
    <p class="credit">© 2026 Rawan Emad</p>
  </footer>
</main>
<script>
const form = document.getElementById('form');
const urlInput = document.getElementById('url');
const pasteBtn = document.getElementById('paste');
const submitBtn = document.getElementById('submit');
const chips = document.getElementById('chips');
const result = document.getElementById('result');
const rtitle = document.getElementById('rtitle');
const rsub = document.getElementById('rsub');
const thumbbox = document.getElementById('thumbbox');
const barfill = document.getElementById('barfill');
const statusEl = document.getElementById('status');
const noteEl = document.getElementById('note');
const dl = document.getElementById('dl');
const errorEl = document.getElementById('error');

let quality = 'best';
let polling = null;
let finished = false;

chips.addEventListener('click', (e) => {
  const chip = e.target.closest('.chip');
  if (!chip) return;
  quality = chip.dataset.q;
  chips.querySelectorAll('.chip').forEach((c) => {
    const on = c === chip;
    c.classList.toggle('is-active', on);
    c.setAttribute('aria-checked', on ? 'true' : 'false');
  });
});

pasteBtn.addEventListener('click', async () => {
  try {
    const text = await navigator.clipboard.readText();
    if (text) urlInput.value = text.trim();
  } catch (err) {
    urlInput.focus();
  }
});

function showError(message) {
  errorEl.textContent = message;
  errorEl.hidden = false;
}

function clearError() {
  errorEl.hidden = true;
  errorEl.textContent = '';
}

function fmtDuration(sec) {
  if (!sec) return '';
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return `${m}:${String(s).padStart(2, '0')}`;
}

function fmtSize(bytes) {
  if (!bytes) return '';
  const mb = bytes / (1024 * 1024);
  return mb >= 1 ? `${mb.toFixed(1)} MB` : `${Math.round(bytes / 1024)} KB`;
}

function setThumb(src) {
  if (src) {
    thumbbox.innerHTML = '';
    const img = document.createElement('img');
    img.src = src;
    img.alt = '';
    img.loading = 'lazy';
    img.onerror = () => { thumbbox.textContent = 'Video'; };
    thumbbox.appendChild(img);
  }
}

function render(job) {
  if (job.title) rtitle.textContent = job.title;
  setThumb(job.thumbnail);

  const bits = [];
  if (job.uploader) bits.push(job.uploader);
  if (job.duration) bits.push(fmtDuration(job.duration));
  if (job.height) bits.push(`${job.height}p`);
  if (job.status === 'done' && job.size) bits.push(fmtSize(job.size));
  rsub.textContent = bits.join(' · ');

  if (job.note) {
    noteEl.textContent = job.note;
    noteEl.hidden = false;
  } else {
    noteEl.hidden = true;
    noteEl.textContent = '';
  }

  barfill.style.width = `${job.progress || 0}%`;

  if (job.status === 'done') {
    statusEl.textContent = 'Done';
    dl.href = `/api/file/${job.id}`;
    dl.setAttribute('download', job.filename || '');
    dl.hidden = false;
    submitBtn.disabled = false;
    submitBtn.textContent = 'Download another video';
    finished = true;
  } else if (job.status === 'processing') {
    statusEl.textContent = 'Processing the file…';
  } else if (job.status === 'error') {
    showError(job.error || 'Something went wrong while downloading.');
    result.hidden = true;
    submitBtn.disabled = false;
    submitBtn.textContent = 'Download video';
  } else if (job.progress) {
    statusEl.textContent = `Downloading… ${job.progress}%${job.speed ? ' · ' + job.speed : ''}`;
  } else {
    statusEl.textContent = 'Getting the link…';
  }
}

async function poll(id) {
  try {
    const res = await fetch(`/api/jobs/${id}`);
    if (!res.ok) throw new Error('job gone');
    const job = await res.json();
    render(job);
    if (job.status === 'done' || job.status === 'error') {
      clearInterval(polling);
      polling = null;
      return;
    }
  } catch (err) {
    clearInterval(polling);
    polling = null;
    submitBtn.disabled = false;
    submitBtn.textContent = 'Download video';
    showError('Lost the connection. Try again.');
  }
}

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (finished) {
    finished = false;
    urlInput.value = '';
    result.hidden = true;
    dl.hidden = true;
    submitBtn.textContent = 'Download video';
    urlInput.focus();
    return;
  }
  const url = urlInput.value.trim();
  clearError();
  if (!url) {
    showError('Paste the video link first.');
    urlInput.focus();
    return;
  }
  submitBtn.disabled = true;
  submitBtn.textContent = 'Starting…';
  result.hidden = false;
  dl.hidden = true;
  rtitle.textContent = 'Preparing…';
  rsub.textContent = '';
  barfill.style.width = '0%';
  statusEl.textContent = 'Getting the link…';
  noteEl.hidden = true;
  noteEl.textContent = '';
  thumbbox.textContent = 'Video';

  try {
    const res = await fetch('/api/download', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, quality }),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || 'Something went wrong with the request.');
    }
    poll(data.job_id);
    polling = setInterval(() => poll(data.job_id), 900);
  } catch (err) {
    result.hidden = true;
    submitBtn.disabled = false;
    submitBtn.textContent = 'Download video';
    showError(err.message || 'Something went wrong. Try again.');
  }
});

</script>
</body>
</html>

'''

JOBS = {}
LOCK = threading.Lock()
SEM = threading.BoundedSemaphore(MAX_CONCURRENT)

HEIGHTS = {"1080": 1080, "720": 720, "480": 480, "360": 360}


def resolve_cookies():
    """COOKIES_PATH, or COOKIES_B64 (base64 of a cookies.txt) for hosts without file mounts."""
    path = os.environ.get("COOKIES_PATH", "").strip()
    if path and Path(path).is_file():
        return path
    blob = os.environ.get("COOKIES_B64", "").strip()
    if blob:
        target = Path(os.environ.get("COOKIES_FILE", "/tmp/videodrop-cookies.txt"))
        try:
            target.write_bytes(base64.b64decode(blob))
            return str(target)
        except Exception:  # noqa: BLE001
            return ""
    return ""


COOKIES_PATH = resolve_cookies()


# ---------------------------------------------------------------- url vetting

def host_allowed(host):
    host = (host or "").lower().rstrip(".")
    if not host:
        return False
    return any(host == allowed or host.endswith("." + allowed) for allowed in ALLOWED_HOSTS)


def is_public_ip(value):
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified)


def resolves_public(host):
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    return bool(infos) and all(is_public_ip(info[4][0]) for info in infos)


def check_hop(url):
    """Validate one URL hop: scheme, no userinfo, allowlisted host, public IPs."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return "bad_url"
    if parsed.scheme not in ("http", "https"):
        return "bad_url"
    if parsed.username or parsed.password:
        return "bad_url"
    host = parsed.hostname or ""
    if not host:
        return "bad_url"
    try:
        ipaddress.ip_address(host)  # bare IP literals are never allowed
        return "bad_url"
    except ValueError:
        pass
    if not host_allowed(host):
        return "not_allowed"
    if not resolves_public(host):
        return "not_allowed"
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Stop urllib from following redirects so each hop can be checked first."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


def is_interstitial(host):
    host = (host or "").lower().rstrip(".")
    return any(host == h or host.endswith("." + h) for h in INTERSTITIAL_HOSTS)


def validate_url(raw):
    """Return (ok, url_for_the_downloader_or_reason).

    The pasted link must be on the allowlist, and every hop this function actually
    fetches must resolve to a public IP. If the platform bounces to one of its own
    consent / sign-in / bot-check pages, the original link is kept: those pages are
    not videos, and the downloader must still receive a supported link.
    """
    url = (raw or "").strip()
    if not url:
        return False, "bad_url"
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url
    original = url

    problem = check_hop(original)
    if problem:
        return False, problem

    opener = urllib.request.build_opener(_NoRedirect)
    for _ in range(MAX_REDIRECTS):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with opener.open(req, timeout=8):
                return True, url
        except urllib.error.HTTPError as exc:
            location = exc.headers.get("Location") if exc.headers else None
            if exc.code in (301, 302, 303, 307, 308) and location:
                target = urljoin(url, location)
                next_host = urlparse(target).hostname
                if is_interstitial(next_host) or not host_allowed(next_host):
                    return True, original
                problem = check_hop(target)
                if problem:
                    return True, original
                url = target
                continue
            return True, url
        except Exception:  # noqa: BLE001 - preflight is best effort
            return True, original
    return True, original


# ---------------------------------------------------------------- download work

def video_format(quality):
    if quality in HEIGHTS:
        height = HEIGHTS[quality]
        return (f"bv*[height<={height}][ext=mp4]+ba[ext=m4a]/"
                f"bv*[height<={height}]+ba/b[height<={height}]/b")
    return "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b"


def human_speed(speed):
    if not speed:
        return ""
    units = ["B/s", "KB/s", "MB/s", "GB/s"]
    value = float(speed)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.0f} {unit}" if unit == "B/s" else f"{value:.1f} {unit}"
        value /= 1024
    return ""


def friendly_error(message):
    low = message.lower()
    if ("sign in to confirm" in low or "not a bot" in low or "login" in low
            or "cookies" in low or "authentication" in low):
        return "This video needs a sign-in, so it can't be downloaded right now."
    if "unsupported url" in low or "not supported" in low:
        return UNSUPPORTED
    if "private" in low:
        return "This video is private, so it can't be downloaded."
    if "unavailable" in low or "removed" in low or "not available" in low:
        return "This video isn't available. Try another link."
    if "time limit" in low or "timed out" in low or "timeout" in low:
        return "This is taking too long. Try again."
    if "longer than" in low:
        return "This video is too long to download."
    if "too large" in low or "filesize" in low:
        return "This file is too large to download."
    if "unexpected response" in low or "unable to extract" in low:
        return "This link couldn't be downloaded. Try another one."
    if "no space" in low:
        return "Not enough space right now. Try again in a while."
    return "Couldn't download this link. Try another one."


def base_opts(job_dir, quality, audio_only, job=None):
    opts = {
        "outtmpl": str(job_dir / "%(title).120B [%(id)s].%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "retries": 2,
        "fragment_retries": 2,
        "socket_timeout": 20,
        "concurrent_fragment_downloads": 3,
        "restrictfilenames": False,
        "windowsfilenames": False,
    }
    if audio_only:
        opts["format"] = "ba/b"
        opts["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }]
    else:
        opts["format"] = video_format(quality)
        opts["merge_output_format"] = "mp4"
    if COOKIES_PATH and Path(COOKIES_PATH).is_file():
        opts["cookiefile"] = COOKIES_PATH
    def within_limits(info, *, incomplete=False):  # noqa: ARG001
        if MAX_DURATION:
            duration = info.get("duration")
            if duration and duration > MAX_DURATION:
                if job is not None:
                    job["rejected"] = "too_long"
                return f"video is longer than {MAX_DURATION} seconds"
        return None

    opts["match_filter"] = within_limits
    return opts


def pick_format(info, quality, audio_only):
    """Choose a concrete format for the requested quality.

    Returns (selector, note, height, expected_bytes). The requested height is a cap:
    a smaller stream is fine, a bigger one is only used when nothing fits, and then
    the caller is told which quality it actually got.
    """
    if audio_only:
        return "ba/b", "", None, None
    if quality not in HEIGHTS:
        return "bv*+ba/b", "", None, None

    cap = HEIGHTS[quality]
    videos = [f for f in info.get("formats") or []
              if f.get("format_id") and (f.get("height") or 0) > 0
              and f.get("vcodec") != "none"]
    if not videos:
        return f"bv*[height<={cap}]+ba/b[height<={cap}]/b", "", None, None

    under = [f for f in videos if (f.get("height") or 0) <= cap]
    if under:
        chosen = max(under, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
        note = ""
    else:
        chosen = min(videos, key=lambda f: (f.get("height") or 10 ** 6, f.get("tbr") or 0))
        got = chosen.get("height")
        note = (f"{quality}p isn't available for this video, "
                f"so this is {got}p." if got else
                f"{quality}p isn't available for this video.")

    fmt_id = chosen["format_id"]
    height = chosen.get("height")
    size = chosen.get("filesize") or chosen.get("filesize_approx")
    if chosen.get("acodec") == "none":
        selector = f"{fmt_id}+ba/{fmt_id}"
        audio_size = min((a.get("filesize") or a.get("filesize_approx") or 0)
                         for a in (info.get("formats") or [])
                         if a.get("vcodec") in (None, "none") and a.get("acodec") not in (None, "none")) \
            if any(a.get("vcodec") in (None, "none") for a in info.get("formats") or []) else 0
        if size:
            size = size + (audio_size or 0)
    else:
        selector = fmt_id
    return selector, note, height, size


def pick_output(job_dir, audio_only):
    files = [p for p in job_dir.iterdir() if p.is_file() and p.stat().st_size > 0]
    if not files:
        return None
    if audio_only:
        audio = [p for p in files if p.suffix.lower() in (".mp3", ".m4a", ".opus", ".aac")]
        if audio:
            return max(audio, key=lambda p: p.stat().st_size)
    return max(files, key=lambda p: p.stat().st_size)


def run_job(job_id, url, quality, audio_only):
    job = JOBS[job_id]
    job_dir = DOWNLOAD_ROOT / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    job["started_at"] = time.time()

    def hook(data):
        if time.time() - job["started_at"] > JOB_TIMEOUT:
            raise TimeoutError("time limit reached")
        info = data.get("info_dict") or {}
        if not job.get("title") and info.get("title"):
            job["title"] = info.get("title")
            job["thumbnail"] = info.get("thumbnail")
            job["uploader"] = info.get("uploader") or info.get("channel")
            job["duration"] = info.get("duration")
        if data.get("status") == "downloading":
            job["status"] = "downloading"
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            got = data.get("downloaded_bytes") or 0
            if total:
                job["progress"] = max(1, min(98, int(got * 100 / total)))
            job["speed"] = human_speed(data.get("speed"))
            if MAX_FILESIZE and total and total > MAX_FILESIZE:
                job["rejected"] = "too_big"
                raise ValueError("file too large")
        elif data.get("status") == "finished":
            job["status"] = "processing"
            job["progress"] = 99
            job["speed"] = ""

    with SEM:
        job["status"] = "starting"
        try:
            probe_opts = base_opts(job_dir, quality, audio_only, job)
            probe_opts.pop("progress_hooks", None)
            with yt_dlp.YoutubeDL(probe_opts) as probe:
                info = probe.extract_info(url, download=False) or {}
            if info.get("entries"):
                info = info["entries"][0] or {}

            selector, note, height, expected = pick_format(info, quality, audio_only)
            job["title"] = info.get("title") or job.get("title") or ""
            job["thumbnail"] = info.get("thumbnail") or job.get("thumbnail") or ""
            job["uploader"] = info.get("uploader") or info.get("channel") or ""
            job["duration"] = info.get("duration") or 0
            job["height"] = height
            job["note"] = note
            if expected and MAX_FILESIZE and expected > MAX_FILESIZE:
                job["rejected"] = "too_big"
                raise ValueError("file too large")

            opts = base_opts(job_dir, quality, audio_only, job)
            opts["format"] = selector
            opts["progress_hooks"] = [hook]
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.process_ie_result(info, download=True)
            path = pick_output(job_dir, audio_only)
            if path is None:
                if job.get("rejected") == "too_long":
                    raise ValueError("video is longer than the limit")
                if job.get("rejected") == "too_big":
                    raise ValueError("file too large")
                raise RuntimeError("no output file produced")
            if MAX_FILESIZE and path.stat().st_size > MAX_FILESIZE:
                raise ValueError("file too large")
            job["title"] = job.get("title") or info.get("title") or path.stem
            job["thumbnail"] = job.get("thumbnail") or info.get("thumbnail")
            job["duration"] = job.get("duration") or info.get("duration")
            job["path"] = str(path)
            job["filename"] = path.name
            job["size"] = path.stat().st_size
            job["status"] = "done"
            job["progress"] = 100
            job["finished_at"] = time.time()
        except Exception as exc:  # noqa: BLE001
            job["status"] = "error"
            job["error"] = friendly_error(str(exc))
            job["debug"] = str(exc)[:600]
            shutil.rmtree(job_dir, ignore_errors=True)
            job["finished_at"] = time.time()


def public_job(job_id):
    job = JOBS[job_id]
    return {
        "id": job_id,
        "status": job["status"],
        "progress": job["progress"],
        "title": job.get("title") or "",
        "thumbnail": job.get("thumbnail") or "",
        "uploader": job.get("uploader") or "",
        "duration": job.get("duration") or 0,
        "height": job.get("height") or 0,
        "note": job.get("note") or "",
        "speed": job.get("speed") or "",
        "filename": job.get("filename") or "",
        "size": job.get("size") or 0,
        "error": job.get("error") or "",
    }


def client_key():
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip() or "unknown"
    return request.remote_addr or "unknown"


def cleaner():
    while True:
        time.sleep(300)
        now = time.time()
        with LOCK:
            expired = [jid for jid, job in JOBS.items()
                       if job.get("finished_at") and now - job["finished_at"] > JOB_TTL]
        for jid in expired:
            shutil.rmtree(DOWNLOAD_ROOT / jid, ignore_errors=True)
            with LOCK:
                JOBS.pop(jid, None)


threading.Thread(target=cleaner, daemon=True).start()


# ---------------------------------------------------------------- web layer

@app.before_request
def require_password():
    if not APP_PASSWORD:
        return None
    auth = request.authorization
    if auth and auth.username and auth.password == APP_PASSWORD:
        return None
    return Response("Password required", 401, {"WWW-Authenticate": 'Basic realm="VideoDrop"'})


@app.after_request
def harden(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


@app.get("/")
def index():
    return Response(INDEX_HTML, mimetype="text/html")


@app.get("/api/health")
def health():
    return jsonify({"ok": True})


@app.post("/api/download")
def start_download():
    data = request.get_json(silent=True) or {}
    quality = (data.get("quality") or "best").strip()
    audio_only = quality == "audio"
    ok, result = validate_url(data.get("url") or "")
    if not ok:
        if result == "too_many_redirects":
            return jsonify({"error": "This link redirects too much. Try another one."}), 400
        if result == "bad_url":
            return jsonify({"error": "That link doesn't look right. Paste the full video link."}), 400
        return jsonify({"error": UNSUPPORTED}), 400

    client = client_key()
    with LOCK:
        active = [job for job in JOBS.values() if job["status"] in ACTIVE_STATES]
        if len(active) >= MAX_CONCURRENT * 3:
            return jsonify({"error": "Too many downloads right now. Try again in a minute."}), 429
        mine = [job for job in active if job.get("client") == client]
        if len(mine) >= MAX_PER_CLIENT:
            return jsonify({"error": "You already have downloads running. Wait for them to finish."}), 429
        job_id = uuid.uuid4().hex[:12]
        JOBS[job_id] = {"id": job_id, "status": "queued", "progress": 0,
                        "client": client, "created_at": time.time()}
    threading.Thread(target=run_job, args=(job_id, result, quality, audio_only), daemon=True).start()
    return jsonify({"job_id": job_id}), 202


@app.get("/api/jobs/<job_id>")
def job_status(job_id):
    with LOCK:
        if job_id not in JOBS:
            return jsonify({"error": "Not found"}), 404
        return jsonify(public_job(job_id))


@app.get("/api/file/<job_id>")
def job_file(job_id):
    with LOCK:
        job = JOBS.get(job_id)
    if not job or job["status"] != "done" or not job.get("path"):
        abort(404)
    path = Path(job["path"])
    if not path.is_file():
        abort(404)
    return send_file(path, as_attachment=True, download_name=job["filename"],
                     mimetype="application/octet-stream", conditional=True)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)), threaded=True)
