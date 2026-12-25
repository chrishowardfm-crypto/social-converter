# ClipShift

A single-page, no-account social video resizing and conversion utility. The project includes a FastAPI backend, FFmpeg/FFprobe processing, a face-aware crop heuristic, a responsive static frontend, Docker deployment, and automated integration tests.

## Features implemented

- Upload local MP4, MOV, M4V, MKV, WebM, AVI, MPEG, 3GP and TS files (500 MB default cap).
- Import a public direct HTTPS video-file URL, with public-IP validation, pinned-IP TLS connection, no redirects, byte cap and no page scraping. Platform watch/post links are deliberately not downloaded.
- FFprobe inspection for dimensions, duration, codec, frame rate, audio stream and file size.
- Central JSON platform preset database: 26 practical presets across YouTube, Instagram, TikTok, Snapchat and Facebook.
- Smart crop: samples 11 frames with OpenCV's frontal-face Haar detector; when faces are detected in wide-to-tall conversions, it centers the crop on the median detected face location. Otherwise it uses a centered crop. This is a lightweight face heuristic, not general object/animal/product recognition or semantic scene understanding.
- Fit mode (letterbox) and blurred-background mode.
- FFmpeg conversion to MP4 H.264, MP4 H.265, WebM VP9, WebM AV1 (when the installed FFmpeg has the encoder), MOV H.264, MKV H.264 and short GIF (15-second cap).
- Audio stream mapping and AAC/Opus encoding for supported video outputs; GIF has no audio.
- Genuine FFmpeg progress, result preview, file metadata and download.
- Temporary session files are removed on user reset, process shutdown, and a 15-minute cleanup sweep after one hour of inactivity. No accounts or persistent user video library.
- Two concurrent FFmpeg workers by default; further jobs queue in-process.

## Important engineering boundaries

This is a working self-hosted application, not an unlimited free public SaaS. Video encoding is CPU- and storage-intensive. A public service needs a properly sized server, reverse proxy, per-IP abuse controls, durable job queue, shared object storage, monitoring and horizontal worker fleet. The included in-process queue and job registry are suitable for a single instance / personal deployment, not millions of concurrent users. The app does not claim unlimited free processing.

The smart crop is deliberately conservative. It uses a face detector, not a general-purpose object detector or AI scene reconstruction model. It will not move text overlays, recognize all animals/products, expand backgrounds with generative AI, or guarantee safe zones for platform UI. Use Fit or Blurred background if crop loss is unacceptable. Low-resolution footage is never described as restored by upscaling.

The preset library is a practical export-target library, not a promise that every platform accepts every upload in every region, account type or publishing surface. Some current official platform guidance is published for advertising/API placements rather than organic uploads. Format dimensions are common target canvases; the app does not enforce account-specific duration or upload-size caps because those differ by publishing route and change over time.

## Run locally (Windows 10 / macOS / Linux)

1. Install Python 3.11 or newer.
2. Install FFmpeg and FFprobe and ensure both commands are on PATH.
3. Open a terminal in this folder and create a virtual environment:

   ```bash
   python -m venv .venv
   # Windows PowerShell: .venv\\Scripts\\Activate.ps1
   # macOS/Linux: source .venv/bin/activate
   pip install -r requirements.txt
   ```

4. Start the app:

   ```bash
   uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```

5. Open http://127.0.0.1:8000.

## Run with Docker

```bash
docker compose up --build
```

Then open http://localhost:8000. Set environment variables to tune `MAX_UPLOAD_BYTES`, `MAX_URL_BYTES`, `MAX_VIDEO_SECONDS`, `MAX_CONCURRENT_JOBS`, and `CLIPSHIFT_DATA`. The default maximum duration is 30 minutes and the default file limit is 500 MB.

## Test

Install requirements plus `pytest` and run:

```bash
pip install pytest httpx
pytest -q
```

Integration tests create synthetic videos with FFmpeg and exercise upload, FFprobe analysis, smart crop conversion, output dimensions, preview, download, fit mode and blurred-background mode.

## Deployment checklist

- Put the app behind HTTPS (Caddy, Nginx or a managed ingress).
- Set a strict request body limit and request timeout at the proxy.
- Run a single Uvicorn worker per process with this in-memory job registry. Do not increase `--workers` without replacing the registry/queue with Redis or another shared job system.
- Mount a dedicated temporary volume with sufficient free space; monitor it.
- Add edge-level per-IP request rate limiting and bot/abuse controls before making it public.
- Set CPU/memory limits and worker concurrency according to the machine. Do not promise unlimited exports.
- For multi-instance scale, move job state to Redis/PostgreSQL, media to private object storage with short-lived signed URLs, and workers to a separate queue consumer deployment.
- Keep FFmpeg and system packages patched. Restrict outbound network access for the importer where possible.

## Platform preset notes and references

The included dimensions are selected export canvases. Platform upload specifications can change and may differ for organic content, ads, API publishing, mobile apps and regional rollouts. Re-check official sources before relying on an account-specific upload limit.

- YouTube: 16:9 is the standard desktop player shape; its upload guidance lists 720p, 1080p, 1440p and 2160p sizes and recommends H.264/AAC-compatible encoding and retaining source frame rate. [YouTube resolution and aspect ratios](https://support.google.com/youtube/answer/6375112) · [YouTube upload encoding settings](https://support.google.com/youtube/answer/1722171)
- Instagram: the Help Center's Reels guidance states a 1.91:1–9:16 range, minimum 30 fps and 720-pixel minimum resolution; 1080×1920 is used here as the full-screen 9:16 target. [Instagram Reels size and aspect ratios](https://help.instagram.com/1038071743007909) · [Meta Reels ad specification (ad-only context)](https://www.facebook.com/business/ads-guide/update/video/instagram-reels)
- TikTok: its official Ads Manager specification supports 9:16 (recommended), 16:9 and 1:1 for non-Spark in-feed ads, with format and file constraints specific to ads. These are not asserted as universal organic-post rules. [TikTok in-feed ad specs](https://ads.tiktok.com/resources/help/article/tiktok-auction-in-feed-ads)
- Snapchat: Spotlight publishing help explains the in-app publishing flow and eligibility, but does not provide a full technical encoding matrix on that page. 1080×1920 is offered as a conventional 9:16 vertical export target, not an official guaranteed requirement. [Snapchat Spotlight support](https://help.snapchat.com/hc/en-gb/articles/7012288096532-How-do-I-post-to-Spotlight)
- Facebook: Meta's Reels ad guide recommends 9:16 and gives 1440×2560 for that ad placement. This is identified as ad guidance, not a universal organic-upload mandate. [Meta Facebook Reels ad specs](https://www.facebook.com/business/ads-guide/update/video/facebook-facebook-reels/outcome-leads)

## Competitor research snapshot (checked December 2026)

This is a directional review of public plan pages/help pages, not a guarantee that plan terms will remain unchanged. Some providers have multiple tools with different rules.

| Service | Publicly described free-tier friction / strengths | Product implication |
|---|---|---|
| Kapwing | Help documentation lists a 250 MB free-workspace upload limit. Export duration has changed over time; a recent community post says the free cap returned to 4 minutes, after earlier 1-minute restrictions. Free export quality/watermark restrictions are commonly reported. | Avoid account gating, export-duration surprises and watermark restrictions. |
| VEED | Official help says free exports are 720p; its video-editor page says free exports carry a watermark. | Offer clean exports and keep the workflow narrower than a full editor. |
| Clideo | Free visitors can use it without registration, but free exports include a watermark; visitor uploads are limited to 500 MB. | No-watermark output is a clear differentiator. |
| Canva | Video resize presets cover major social channels, but the resize/Magic Switch workflow requires sign-in and Magic Switch is Pro; free exports can be watermark-free when only free assets are used. | Avoid requiring an account or editing a full design to resize. |
| Adobe Express | A broader creative editor with video features and a free tier; it is not a focused, no-account batch conversion utility. The reviewed pricing page distinguishes Free and Premium features, but does not make a universal standalone video-resize quota clear. | Compete on a single-purpose flow, not broad creative tooling. |
| Media.io | Pricing pages distinguish registered and non-registered users; the converter pricing page lists a 100 MB maximum and a small daily conversion allowance for non-registered users. The broader editor free trial lists 720p and watermarking, while its FAQ says watermark treatment differs by tool. | Keep limits explicit and don't generalize one tool's watermark rule to the whole suite. |
| FreeConvert | Its pricing page describes 20 free conversion minutes per day and a 5-minute-per-file free limit; the website advertises up to 1 GB maximum file size for the public converter. | A per-file duration quota is a common free-tier boundary; ClipShift instead has a configurable source-duration ceiling. |
| Ezgif | Video resizer/converter pages advertise no sign-up and no watermark, with a 200 MB upload limit and one-hour automatic deletion. Some functions can run locally in the browser. | Privacy-conscious temporary processing and no signup are already market expectations; ClipShift adds multi-platform presets and broader output codecs. |
| Flixier | Official pricing lists 10 minutes of export per month, 720p and a watermark on the free plan; paid plans unlock higher export quality and watermark removal. | Avoid monthly export-minute allowances and forced branding. |

Official/public plan sources: [Kapwing upload/export FAQ](https://www.kapwing.com/help/subscription-faq/), [VEED export help](https://support.veed.io/en/articles/10531327-how-to-export-your-project), [Clideo usage limits](https://help.clideo.com/hc/en-us/articles/4412770604562-Are-there-any-usage-limitations), [Canva video resize](https://www.canva.com/features/video-resize/), [Adobe Express pricing](https://www.adobe.com/express/pricing), [Media.io pricing](https://www.media.io/pricing-basic.html), [FreeConvert pricing](https://www.freeconvert.com/pricing/), [Ezgif video resize](https://ezgif.com/resize-video), [Flixier pricing](https://flixier.com/pricing).

Independent/community feedback is anecdotal, not a representative survey. Recent Reddit threads mention free export caps, watermark frustration, changing restrictions and occasional export reliability problems. Those themes support a focused workflow and transparent status/error handling, but individual reports should not be treated as proof of systemic defects: [Kapwing free export discussion](https://www.reddit.com/r/Kapwing/comments/1xauczx/what_are_some_good_free_alternatives_to_kapwing/), [VEED export issue thread](https://www.reddit.com/r/VEED_Community/comments/1lhca8x/veed_wont_export_or_download/).

The project differentiates through a one-task workflow, no account, no forced watermark, configurable local hosting, temporary processing, and explicit import limitations. It does not claim to outperform these services in AI subject understanding, infrastructure scale or guaranteed speed.

## Operational defaults

The app applies a simple in-process limit of 60 upload/import/convert requests per client IP per rolling minute and caps concurrent FFmpeg work at two by default. This is a basic single-process guard, not a substitute for edge WAF/rate limiting, a distributed quota store, or authenticated admin controls in a public multi-instance service. If deployed behind a reverse proxy, configure real client-IP handling only for trusted proxy addresses.
