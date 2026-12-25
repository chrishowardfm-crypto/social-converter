# ClipShift verification report

**Verification run:** 22 December 2026 (UTC environment date may differ from user locale)

## Automated results

- `python -m py_compile app/main.py` — passed.
- `node --check app/static/app.js` — passed.
- `PYTHONPATH=. pytest -q` — **5 passed**.
- ZIP integrity check (`ZipFile.testzip`) — passed.

## Integration coverage

1. Static app route, health endpoint and five-platform format database.
2. Upload, FFprobe metadata extraction, 640×360 landscape to 1080×1920 portrait conversion, preview response and downloadable output.
3. Portrait source conversion using both fit/letterbox and blurred-background framing.
4. Output encoders/containers: H.264 MP4, H.265 MP4, VP9 WebM, AV1 WebM, H.264 MOV, H.264 MKV and GIF.
5. URL importer rejects non-HTTPS URLs, localhost and loopback IPs.

The platform preset JSON contains 29 practical presets across YouTube, Instagram, TikTok, Snapchat and Facebook.

## Not verified by these tests

- Live import from a real external direct-video URL (the test environment does not validate every remote host/CDN behavior).
- Real uploads to social-media accounts or acceptance by every platform's organic, advertising and API publishing pathways.
- Cross-browser playback on physical iOS/Android devices.
- Long-duration / 500 MB stress tests, concurrent multi-host load, production security penetration tests, or millions-of-users scale.
- General object/animal/product recognition, moving-object tracking, subtitle OCR/repositioning or generative background extension. The implemented smart crop is a sampled frontal-face heuristic with centered-crop fallback.

The successful automated tests demonstrate the implemented conversion paths in this environment; they are not a guarantee that no runtime issue can occur on every host, source file, browser, or deployment configuration.
