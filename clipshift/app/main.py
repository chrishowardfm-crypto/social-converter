from __future__ import annotations
import asyncio, http.client, ipaddress, json, os, re, shutil, socket, ssl, subprocess, tempfile, threading, time, uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError

import cv2
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, BackgroundTasks, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, HttpUrl

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
SPECS = json.loads((ROOT / "specs.json").read_text())
DATA = Path(os.getenv("CLIPSHIFT_DATA", "/tmp/clipshift"))
DATA.mkdir(parents=True, exist_ok=True)
MAX_UPLOAD = int(os.getenv("MAX_UPLOAD_BYTES", str(500 * 1024 * 1024)))
MAX_URL_BYTES = int(os.getenv("MAX_URL_BYTES", str(500 * 1024 * 1024)))
MAX_DURATION = int(os.getenv("MAX_VIDEO_SECONDS", "1800"))
FFMPEG = os.getenv("FFMPEG_BINARY", "ffmpeg")
FFPROBE = os.getenv("FFPROBE_BINARY", "ffprobe")
JOBS: dict[str, dict] = {}
LOCK = threading.Lock()
PROCESS_SLOTS = threading.BoundedSemaphore(int(os.getenv("MAX_CONCURRENT_JOBS", "2")))
CLEANUP_TASK = None
RATE_BUCKETS = defaultdict(deque)

@asynccontextmanager
async def lifespan(app):
    global CLEANUP_TASK
    cutoff=time.time()-3600
    for item in DATA.iterdir():
        try:
            if item.is_dir() and item.stat().st_mtime<cutoff: shutil.rmtree(item,ignore_errors=True)
        except OSError: pass
    CLEANUP_TASK=asyncio.create_task(cleanup_loop())
    try:
        yield
    finally:
        if CLEANUP_TASK:
            CLEANUP_TASK.cancel()
        for item in DATA.iterdir():
            if item.is_dir(): shutil.rmtree(item,ignore_errors=True)

app = FastAPI(title="ClipShift", version="1.0.0", lifespan=lifespan)

@app.middleware("http")
async def basic_rate_limit(request: Request, call_next):
    if request.url.path in {"/api/upload", "/api/import", "/api/convert"}:
        ip = request.client.host if request.client else "unknown"
        now = time.time()
        with LOCK:
            bucket = RATE_BUCKETS[ip]
            while bucket and bucket[0] < now - 60: bucket.popleft()
            if len(bucket) >= 60:
                return JSONResponse({"detail":"Too many requests. Please wait a minute and try again."}, status_code=429)
            bucket.append(now)
    return await call_next(request)

class ImportRequest(BaseModel):
    url: str

class ConvertRequest(BaseModel):
    job_id: str
    format_id: str
    platform: str
    output: str = "mp4-h264"
    framing: str = "smart"

OUTPUTS = {
    "mp4-h264": ("mp4", "libx264", "aac", ["-preset", "medium", "-crf", "18", "-movflags", "+faststart"]),
    "mp4-h265": ("mp4", "libx265", "aac", ["-preset", "medium", "-crf", "22", "-tag:v", "hvc1", "-movflags", "+faststart"]),
    "webm-vp9": ("webm", "libvpx-vp9", "libopus", ["-crf", "30", "-b:v", "0", "-row-mt", "1"]),
    "webm-av1": ("webm", "libsvtav1", "libopus", ["-crf", "35", "-preset", "8"]),
    "mov": ("mov", "libx264", "aac", ["-preset", "medium", "-crf", "18"]),
    "mkv": ("mkv", "libx264", "aac", ["-preset", "medium", "-crf", "18"]),
    "gif": ("gif", "gif", None, [])
}


def run_probe(path: Path) -> dict:
    try:
        raw = subprocess.check_output([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], stderr=subprocess.STDOUT, timeout=45)
        data = json.loads(raw)
    except Exception as exc:
        raise ValueError("This file could not be read as a supported video.") from exc
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if not video:
        raise ValueError("No video stream was found in this file.")
    duration = float(data.get("format", {}).get("duration") or video.get("duration") or 0)
    if duration <= 0 or duration > MAX_DURATION:
        raise ValueError(f"Video duration must be between 1 second and {MAX_DURATION // 60} minutes.")
    w, h = int(video.get("width", 0)), int(video.get("height", 0))
    rotation = 0
    for side in video.get("side_data_list", []):
        rotation = int(side.get("rotation", 0))
    if abs(rotation) in (90, 270): w, h = h, w
    fps_str = video.get("avg_frame_rate", "0/1")
    try:
        a,b = fps_str.split("/"); fps = round(float(a)/float(b), 2) if float(b) else 0
    except Exception: fps = 0
    return {"width":w,"height":h,"duration":round(duration,2),"fps":fps,"codec":video.get("codec_name","unknown"),"has_audio":any(s.get("codec_type")=="audio" for s in data.get("streams",[])),"size":path.stat().st_size,"format":data.get("format",{}).get("format_name","unknown")}


def new_job(path: Path, filename: str, source: str) -> dict:
    try: meta = run_probe(path)
    except ValueError as e: shutil.rmtree(path.parent, ignore_errors=True); raise HTTPException(400, str(e))
    jid = uuid.uuid4().hex
    job = {"id":jid,"dir":str(path.parent),"input":str(path),"filename":Path(filename).name[:120],"source":source,"metadata":meta,"status":"ready","stage":"Ready to convert","progress":0,"created":time.time(),"output":None,"output_meta":None,"error":None}
    with LOCK: JOBS[jid] = job
    return {"job_id":jid,"metadata":meta,"status":"ready"}

@app.get("/api/health")
def health():
    return {"ok":True,"ffmpeg":shutil.which(FFMPEG) is not None,"ffprobe":shutil.which(FFPROBE) is not None,"version":"1.0.0"}

@app.get("/api/specs")
def specs(): return SPECS

@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    name = Path(file.filename or "video").name
    if Path(name).suffix.lower() not in {".mp4",".mov",".m4v",".mkv",".webm",".avi",".mpeg",".mpg",".3gp",".ts"}:
        raise HTTPException(415, "Choose a supported video file (MP4, MOV, MKV, WebM, AVI, MPEG or 3GP).")
    folder = DATA / uuid.uuid4().hex; folder.mkdir()
    dest = folder / "source" + Path(name).suffix.lower() if False else folder / ("source" + Path(name).suffix.lower())
    size = 0
    try:
        with dest.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD: raise HTTPException(413, f"Upload exceeds the {MAX_UPLOAD//(1024*1024)} MB limit.")
                out.write(chunk)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True); raise
    finally: await file.close()
    return new_job(dest, name, "upload")


def validate_public_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise HTTPException(400, "Use a public HTTPS direct-video URL. Login-protected and page URLs are not supported.")
    host = parsed.hostname.lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal", ".localhost")):
        raise HTTPException(400, "This URL host is not allowed.")
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        ips = {ipaddress.ip_address(info[4][0]) for info in infos}
    except Exception: raise HTTPException(400, "The URL host could not be resolved.")
    if not ips or any(not ip.is_global for ip in ips): raise HTTPException(400, "Private or local network addresses are not allowed.")
    return url

class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connect to the already-validated public IP while retaining TLS hostname verification."""
    def __init__(self, host, ip, timeout=25):
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self.pinned_ip = ip
    def connect(self):
        raw = socket.create_connection((self.pinned_ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)

@app.post("/api/import")
def import_url(req: ImportRequest):
    current = validate_public_url(req.url)
    parsed = urlparse(current)
    try:
        resolved = sorted({str(ipaddress.ip_address(x[4][0])) for x in socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM) if ipaddress.ip_address(x[4][0]).is_global})
    except Exception: resolved=[]
    if not resolved: raise HTTPException(400, "The URL host did not resolve to a public IP address.")
    folder = DATA / uuid.uuid4().hex; folder.mkdir()
    dest = folder / "source.download"
    conn = PinnedHTTPSConnection(parsed.hostname, resolved[0], timeout=25)
    try:
        path = parsed.path or "/"
        if parsed.query: path += "?" + parsed.query
        conn.request("GET", path, headers={"User-Agent":"ClipShift/1.0 media-import","Accept":"video/*,application/octet-stream;q=0.9"})
        response = conn.getresponse()
        if response.status != 200: raise HTTPException(400, "The direct video URL did not return a downloadable file.")
        ctype = response.getheader("Content-Type", "").split(";",1)[0].strip().lower()
        if not (ctype.startswith("video/") or ctype == "application/octet-stream"):
            raise HTTPException(415, "That URL does not serve a direct video file. Social profile, post and watch-page URLs are not downloadable sources.")
        length = int(response.getheader("Content-Length") or 0)
        if length > MAX_URL_BYTES: raise HTTPException(413, "The linked video exceeds the import size limit.")
        with dest.open("wb") as out:
            total = 0
            while chunk := response.read(1024*1024):
                total += len(chunk)
                if total > MAX_URL_BYTES: raise HTTPException(413, "The linked video exceeds the import size limit.")
                out.write(chunk)
        if dest.stat().st_size == 0: raise HTTPException(400, "The URL returned an empty file.")
        return new_job(dest, "linked-video", "direct URL")
    except HTTPException:
        shutil.rmtree(folder, ignore_errors=True); raise
    except (http.client.HTTPException, OSError, TimeoutError) as exc:
        shutil.rmtree(folder, ignore_errors=True); raise HTTPException(400, "Could not retrieve this direct video URL. Check that it is public and permits direct downloads.") from exc
    finally: conn.close()


def detect_face_focus(path: Path, source_w: int, source_h: int, target_w: int, target_h: int) -> float | None:
    """Sample frames and estimate a stable horizontal crop center from frontal faces."""
    if source_w / source_h <= target_w / target_h: return None
    crop_w = int(source_h * target_w / target_h)
    if crop_w >= source_w: return None
    cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    detector = cv2.CascadeClassifier(cascade_path)
    if detector.empty(): return None
    cap = cv2.VideoCapture(str(path)); duration = cap.get(cv2.CAP_PROP_FRAME_COUNT) / max(cap.get(cv2.CAP_PROP_FPS), 1)
    centers=[]
    for sec in [duration*x/12 for x in range(1,12)]:
        cap.set(cv2.CAP_PROP_POS_MSEC, sec*1000); ok, frame = cap.read()
        if not ok: continue
        scale = min(1.0, 640/frame.shape[1]); small=cv2.resize(frame,None,fx=scale,fy=scale) if scale<1 else frame
        gray=cv2.cvtColor(small,cv2.COLOR_BGR2GRAY)
        faces=detector.detectMultiScale(gray,scaleFactor=1.12,minNeighbors=5,minSize=(28,28))
        if len(faces):
            # The largest detected face is treated as the primary visual anchor.
            x,y,w,h=max(faces,key=lambda f:f[2]*f[3]); centers.append((x+w/2)/small.shape[1]*source_w)
    cap.release()
    if not centers: return None
    centers.sort(); return float(centers[len(centers)//2])


def ffmpeg_convert(job: dict, target: dict, output_key: str, framing: str):
    folder=Path(job["dir"]); src=Path(job["input"]); ext, vcodec, acodec, opts=OUTPUTS[output_key]
    dest=folder / f"converted.{ext}"
    sw,sh=job["metadata"]["width"],job["metadata"]["height"]; tw,th=target["width"],target["height"]
    # Never upscale beyond requested canvas: small source images are padded, not interpolated as "restored" detail.
    if framing == "smart":
        with LOCK: job.update(stage="Sampling frames for face-aware framing")
        focus = detect_face_focus(src,sw,sh,tw,th)
    else:
        focus = None
    if framing == "contain":
        vf=f"scale={tw}:{th}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
    elif framing == "blur":
        vf=f"[0:v]split[fg][bg];[bg]scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th},boxblur=30:10[blur];[fg]scale={tw}:{th}:force_original_aspect_ratio=decrease[front];[blur][front]overlay=(W-w)/2:(H-h)/2,setsar=1[outv]"
    else:
        # Cover crop. For wide-to-tall crops, keep the median detected face near the center.
        if sw/sh > tw/th:
            cropw=min(sw, int(sh*tw/th)); x="(iw-ow)/2"
            if focus is not None:
                xval=max(0,min(sw-cropw,focus-cropw/2)); x=f"{int(xval)}"
            vf=f"crop={cropw}:{sh}:{x}:0,scale={tw}:{th}:flags=lanczos,setsar=1"
        else:
            croph=min(sh, int(sw*th/tw)); vf=f"crop={sw}:{croph}:0:(ih-oh)/2,scale={tw}:{th}:flags=lanczos,setsar=1"
    with LOCK: job.update(stage="Preparing the destination frame")
    cmd=[FFMPEG,"-hide_banner","-y","-i",str(src)]
    if framing == "blur" and output_key != "gif":
        cmd += ["-filter_complex",vf,"-map","[outv]","-map","0:a?"]
    else:
        cmd += ["-map","0:v:0","-map","0:a?","-vf",vf]
    cmd += ["-pix_fmt","yuv420p"]
    fps=job["metadata"].get("fps",0)
    if fps and fps>60: cmd += ["-r","60"]
    if output_key=="gif":
        if job["metadata"]["duration"]>15: raise ValueError("GIF export is limited to videos of 15 seconds or less. Trim the source and try again.")
        gif_vf = vf if not (framing == "blur") else f"scale={tw}:{th}:force_original_aspect_ratio=decrease,pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=black"
        cmd=[FFMPEG,"-hide_banner","-y","-i",str(src),"-filter_complex",f"[0:v]{gif_vf},fps=15,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer"]
    else:
        cmd += ["-c:v",vcodec,*opts]
        if job["metadata"]["has_audio"]: cmd += ["-c:a",acodec,"-b:a","192k"]
        else: cmd += ["-an"]
        cmd += ["-max_muxing_queue_size","2048"]
    cmd += ["-progress","pipe:1","-nostats",str(dest)]
    with LOCK:
        job.update(status="processing",stage="Preparing video",progress=0)
    proc=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1)
    duration=max(job["metadata"]["duration"],1)
    assert proc.stdout is not None
    for line in proc.stdout:
        line=line.strip()
        if line.startswith("out_time_ms="):
            try:
                seconds=int(line.split("=",1)[1])/1_000_000
                progress=min(96,round(seconds/duration*96))
                with LOCK: job.update(progress=progress,stage="Encoding video")
            except ValueError: pass
        elif line=="progress=end":
            with LOCK: job.update(progress=98,stage="Finalizing file")
    stderr=proc.stderr.read() if proc.stderr else ""
    code=proc.wait()
    if code != 0 or not dest.exists() or dest.stat().st_size<100:
        raise RuntimeError((stderr[-1200:] or "FFmpeg could not complete this conversion.").strip())
    outmeta=run_probe(dest) if ext!="gif" else {"width":tw,"height":th,"duration":job["metadata"]["duration"],"fps":15,"size":dest.stat().st_size,"codec":"gif","has_audio":False}
    with LOCK: job.update(status="complete",stage="Ready to download",progress=100,output=str(dest),output_meta=outmeta,output_name=f"clipshift-{target['id']}.{ext}")


def run_job(jid: str, target: dict, output_key: str, framing: str):
    with LOCK: job=JOBS.get(jid)
    if not job: return
    PROCESS_SLOTS.acquire()
    try: ffmpeg_convert(job,target,output_key,framing)
    except Exception as exc:
        with LOCK: job.update(status="error",stage="Conversion failed",error=str(exc)[:500])
    finally: PROCESS_SLOTS.release()

@app.post("/api/convert")
def convert(req: ConvertRequest, background: BackgroundTasks):
    with LOCK: job=JOBS.get(req.job_id)
    if not job: raise HTTPException(404,"Video session not found. Upload your video again.")
    if job["status"]=="processing": raise HTTPException(409,"This video is already being converted.")
    if job["status"] not in {"ready","error"}: raise HTTPException(409,"This video has already been converted. Upload it again to start a new conversion.")
    target=next((f for f in SPECS.get(req.platform,{}).get("formats",[]) if f["id"]==req.format_id),None)
    if not target: raise HTTPException(400,"Unknown destination format.")
    if req.output not in OUTPUTS: raise HTTPException(400,"Unsupported output codec/container combination.")
    if req.output=="gif" and job["metadata"]["duration"]>15: raise HTTPException(400,"GIF export is limited to 15 seconds.")
    if req.output=="webm-av1" and shutil.which(FFMPEG):
        enc=subprocess.run([FFMPEG,"-hide_banner","-encoders"],capture_output=True,text=True).stdout
        if "libsvtav1" not in enc: raise HTTPException(400,"AV1 encoding is not available in this FFmpeg build. Choose VP9 or MP4 H.264.")
    background.add_task(run_job,req.job_id,target,req.output,req.framing)
    with LOCK: job.update(status="queued",stage="Queued for processing",progress=0,error=None,output=None)
    return {"status":"queued","job_id":req.job_id}

@app.get("/api/jobs/{jid}")
def job_status(jid: str):
    with LOCK: job=JOBS.get(jid)
    if not job: raise HTTPException(404,"Processing session not found.")
    return {k:job.get(k) for k in ("id","status","stage","progress","metadata","output_meta","output_name","error")}

@app.get("/api/download/{jid}")
def download(jid: str):
    with LOCK: job=JOBS.get(jid)
    if not job or job["status"]!="complete" or not job.get("output"): raise HTTPException(404,"Your converted video is not ready yet.")
    return FileResponse(job["output"],filename=job["output_name"],media_type="application/octet-stream")

@app.get("/api/preview/{jid}")
def preview(jid: str):
    with LOCK: job=JOBS.get(jid)
    if not job or job["status"]!="complete" or not job.get("output"): raise HTTPException(404,"Preview is not ready.")
    ext=Path(job["output"]).suffix.lower()
    mime={".mp4":"video/mp4",".mov":"video/quicktime",".mkv":"video/x-matroska",".webm":"video/webm",".gif":"image/gif"}.get(ext,"application/octet-stream")
    return FileResponse(job["output"],media_type=mime)

@app.delete("/api/jobs/{jid}")
def delete_job(jid: str):
    with LOCK: job=JOBS.pop(jid,None)
    if job: shutil.rmtree(job["dir"],ignore_errors=True)
    return {"deleted":bool(job)}

async def cleanup_loop():
    while True:
        await asyncio.sleep(900)
        cutoff=time.time()-3600
        with LOCK:
            stale=[jid for jid,j in JOBS.items() if j.get("created",time.time())<cutoff and j.get("status")!="processing"]
            olddirs=[]
            for jid in stale:
                j=JOBS.pop(jid,None)
                if j: olddirs.append(j.get("dir"))
        for folder in olddirs:
            if folder: shutil.rmtree(folder,ignore_errors=True)
        for item in DATA.iterdir():
            try:
                if item.is_dir() and item.stat().st_mtime<cutoff: shutil.rmtree(item,ignore_errors=True)
            except OSError: pass


app.mount("/",StaticFiles(directory=STATIC,html=True),name="static")
