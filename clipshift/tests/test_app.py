import io, json, subprocess, time
from pathlib import Path
from fastapi.testclient import TestClient
from app.main import app, SPECS


def make_video(path: Path, width=640, height=360, seconds=2):
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=24:duration={seconds}",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)
    ], check=True)


def wait_done(client, jid, timeout=90):
    end=time.time()+timeout
    while time.time()<end:
        data=client.get(f"/api/jobs/{jid}").json()
        if data["status"] in ("complete","error"): return data
        time.sleep(.25)
    raise AssertionError("conversion timed out")


def test_specs_and_static():
    with TestClient(app) as c:
        assert c.get("/").status_code == 200
        specs=c.get("/api/specs").json()
        assert set(specs)=={"youtube","instagram","tiktok","snapchat","facebook"}
        assert sum(len(v["formats"]) for v in specs.values()) >= 25
        assert c.get("/api/health").json()["ffmpeg"]


def test_upload_and_smart_crop_conversion(tmp_path):
    video=tmp_path/"sample.mp4"; make_video(video)
    with TestClient(app) as c:
        with video.open("rb") as f:
            r=c.post("/api/upload",files={"file":("sample.mp4",f,"video/mp4")})
        assert r.status_code==200, r.text
        job=r.json(); assert job["metadata"]["width"]==640
        r=c.post("/api/convert",json={"job_id":job["job_id"],"platform":"instagram","format_id":"ig-reels","output":"mp4-h264","framing":"smart"})
        assert r.status_code==200,r.text
        result=wait_done(c,job["job_id"])
        assert result["status"]=="complete",result.get("error")
        assert result["output_meta"]["width"]==1080 and result["output_meta"]["height"]==1920
        assert c.get(f"/api/preview/{job['job_id']}").status_code==200
        dl=c.get(f"/api/download/{job['job_id']}")
        assert dl.status_code==200 and len(dl.content)>1000


def test_contain_and_blur_modes(tmp_path):
    video=tmp_path/"sample.mp4"; make_video(video,360,640)
    with TestClient(app) as c:
        with video.open("rb") as f: job=c.post("/api/upload",files={"file":("sample.mp4",f,"video/mp4")}).json()
        for framing in ("contain","blur"):
            r=c.post("/api/convert",json={"job_id":job["job_id"],"platform":"youtube","format_id":"yt-landscape-720","output":"mp4-h264","framing":framing})
            assert r.status_code==200,r.text
            result=wait_done(c,job["job_id"])
            assert result["status"]=="complete",result.get("error")
            assert result["output_meta"]["width"]==1280
            # A session can be re-used after removing the prior export in this test.
            c.delete(f"/api/jobs/{job['job_id']}")
            with video.open("rb") as f: job=c.post("/api/upload",files={"file":("sample.mp4",f,"video/mp4")}).json()


def test_additional_output_containers(tmp_path):
    video=tmp_path/"sample.mp4"; make_video(video,320,240,1)
    with TestClient(app) as c:
        for output in ("mp4-h265","webm-vp9","webm-av1","mov","mkv","gif"):
            with video.open("rb") as f: job=c.post("/api/upload",files={"file":("sample.mp4",f,"video/mp4")}).json()
            r=c.post("/api/convert",json={"job_id":job["job_id"],"platform":"youtube","format_id":"yt-square","output":output,"framing":"contain"})
            assert r.status_code==200,(output,r.text)
            result=wait_done(c,job["job_id"])
            assert result["status"]=="complete",(output,result.get("error"))
            assert c.get(f"/api/download/{job['job_id']}").status_code==200
            c.delete(f"/api/jobs/{job['job_id']}")


def test_url_import_rejects_unsafe_or_non_https():
    with TestClient(app) as c:
        assert c.post("/api/import",json={"url":"http://example.com/video.mp4"}).status_code==400
        assert c.post("/api/import",json={"url":"https://127.0.0.1/video.mp4"}).status_code==400
        assert c.post("/api/import",json={"url":"https://localhost/video.mp4"}).status_code==400
