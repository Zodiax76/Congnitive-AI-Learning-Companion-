# Phase 3 — Multi-source content ingestion

Phase 3 turns three kinds of source into the same thing: **segments that keep their exact source
location**. A segment from a video knows its start and end time. A segment from a PDF knows its page,
its paragraph on that page, where that paragraph sits on the page, and whether it was read from a
text layer or by OCR. Notes, quiz explanations and chat answers all cite these locations, so every
claim links back to a moment in a video or a paragraph on a page.

| Source | Pipeline, as the brief gives it | Where it is implemented |
|---|---|---|
| 3.1 YouTube | URL → video validation → metadata extraction → caption availability check → transcript **or** Whisper → pipeline | [`companion/youtube.py`](../../companion/youtube.py) |
| 3.2 Audio/video | upload → file validation → metadata extraction → audio extraction → Whisper → timestamped transcript | [`companion/media.py`](../../companion/media.py) |
| 3.3 PDF | upload → document validation → text extraction → OCR if required → page segmentation → chunking → embedding | [`companion/pdfdoc.py`](../../companion/pdfdoc.py), chunking in [`companion/offline.py`](../../companion/offline.py), embedding in the RAG service |

[`companion/ingest.py`](../../companion/ingest.py) is the front door. `validate_file()` runs at
upload; `extract_file()` runs in the pipeline worker.

## 1. Where each step happens

Validation runs **in the learning service, before anything is stored or queued**, so a bad file gets
an immediate `400` with the reason and leaves nothing behind. The slow steps run **in the pipeline
worker** (Phase 2's durable queue), and each one updates the lesson's status line.

```
browser ──upload──▶ learning service ── validate_file() ──✗──▶ 400 "lecture.mov: this file is not a playable…"
                                     │ ✓ metadata saved as lessons.source_meta, file encrypted at rest
                                     ▼
                              job lesson.ingest ──▶ worker: extract_file() / youtube.ingest()
                                     │   status: "Extracting the audio track" → "Transcribing speech locally (40%)"
                                     ▼            "Page 3 of 12 is scanned — reading it with OCR"
                              job lesson.index ──▶ RAG: page-aware chunks → embeddings → Qdrant
                              job lesson.generate ─▶ study kit (Phases 1–2)
```

The status line goes to the owner's browser over the Phase 2 WebSocket. It is throttled to one
update every 2.5 s, but a new stage always shows immediately (`pipeline.Reporter`).

## 2. YouTube (3.1)

| Step | What happens |
|---|---|
| URL | watch, `youtu.be`, shorts, embed and live URLs, or a bare 11-character ID |
| Validation | When a video is added: YouTube's oEmbed endpoint (≈1 s). *Doesn't exist / removed* → `400`. In the worker: yt-dlp metadata (no download). *Private*, *members-only*, *age-restricted*, or *live or upcoming* → the lesson fails with that reason. Length is no limit for a video with captions; one with none, which Whisper would transcribe on this computer, is refused beyond `COMPANION_MEDIA_MAX_MINUTES` (default 360) |
| Metadata | title, channel and channel URL, duration, thumbnail, description, upload date, view count, tags, **chapters** (title + start time), language, source URL; `metadata_source` records whether yt-dlp, oEmbed or neither answered |
| Caption check | Lists every caption track: language, human-made or auto-generated, translatable. Choice: human-made English → auto-generated English → human-made other language translated to English → auto-generated translated → anything |
| Transcript | Captions become segments with `start` and `end` (`[Music]`-style cues dropped). If youtube-transcript-api is refused (rate limits, blocked addresses), the same captions are fetched by yt-dlp's route (json3). With no usable captions, the worker downloads the audio and runs the same Whisper path as an upload (§3) |
| JavaScript | YouTube's player hides its media behind JavaScript challenges; yt-dlp solves them with `yt-dlp-ejs` (pinned with yt-dlp) on any runtime the machine has: Node.js, deno, bun or QuickJS. With none, a failed download says to install Node.js or deno |
| Player | The embed sends the site's origin as referrer (YouTube refuses with error 153 otherwise). The page listens to the player over postMessage; if it reports an error or hasn't answered in 15 s (YouTube blocked, an extension, a removed video), a card replaces it that opens the video on YouTube, at the moment of the last timestamp clicked. A video whose owner forbids embedding shows that card from the start |
| Recorded | `transcript_source` (`captions`/`whisper`), the full caption check and the chosen track, Whisper's language and model |

**Preview.** `POST /api/lessons/youtube/preview` runs validation, metadata and the caption check
without creating anything. The library's YouTube tab now has a **Check video** step that shows the
thumbnail, channel, length, chapters and what the transcript will come from (e.g. *"✅ human-made
English captions will be used"* or *"🎙️ No captions: the audio will be transcribed locally with
Whisper"*). Then the user adds it.

**Network failures degrade; they don't reject.** Each network boundary is its own small function
(`_oembed`, `_ytdlp_info`, `_caption_tracks`, `_download_audio`). When YouTube can't be reached, the
preview says so and still allows adding; the worker tries again. Only a definite answer from YouTube
(removed, private, live) rejects a video. yt-dlp's errors are turned into sentences (`download_error`).

## 3. Local audio and video (3.2)

| Step | What happens |
|---|---|
| Formats | MP4, MKV, AVI, MOV, WEBM, M4V, MP3, WAV, M4A, AAC, OGG, FLAC, OPUS, WMA |
| Validation | By **contents**, with PyAV (FFmpeg): the file must decode, have an audio track, and be within the length limit. A renamed `.exe` or a silent screen recording is refused at upload |
| Type from contents | An `.mp4` holding only sound is filed as audio; cover art in an MP3 is not counted as video |
| Metadata | container, duration, size, bit rate; audio codec, sample rate, channels, language tag; video codec, resolution, frame rate; title/artist/date tags (a tagged title becomes the lesson title) |
| Audio extraction | The first audio track is decoded and resampled once to **16 kHz mono 16-bit WAV**, Whisper's working format, with progress reported |
| Whisper | faster-whisper `base` with voice-activity detection, through the model layer (`models.transcriber()`). Reports progress as it goes and detects the language |
| Output | Segments `{"text", "start", "end"}` in seconds, plus `transcription: {language, language_probability, duration, model}` |

## 4. PDF (3.3)

| Step | What happens |
|---|---|
| Validation | `%PDF-` header; opens without error; **password-protected → refused** (PDFs that are only owner-locked, which open with an empty password, are accepted); 1–1000 pages (`COMPANION_PDF_MAX_PAGES`). Metadata: title (becomes the lesson title), author, subject, creator, producer, creation date, PDF version |
| Text extraction | pypdfium2 gives each text line with its bounding box. Lines are grouped into **paragraphs** where the vertical gap exceeds 0.9 line-heights |
| OCR if required | A page with fewer than 25 characters of embedded text is rendered at about 180 dpi and read by **RapidOCR** (PP-OCR models on ONNX Runtime, CPU; the models ship in the wheel, so nothing is downloaded). OCR lines go through the same paragraph grouping |
| Page segmentation | Each segment: `{"text", "page", "block", "bbox", "method": "text" \| "ocr", "confidence"}` |
| Chunking | §5 |
| Embedding | The RAG service, unchanged from Phase 2, now stores `page` and `end_loc` with each passage |

`bbox` is `[x0, y0, x1, y1]` as fractions of the page, with the origin at the top left. It doesn't
depend on page size or render resolution, so a later phase can highlight the exact paragraph a
citation points to. The lesson records `text_pages`, `ocr_pages`, `empty_pages`, `ocr_engine` and the
mean OCR confidence. The UI lists the passages page by page, marks scanned pages **OCR 99%**, and
opens the PDF at a page when its number is clicked.

## 5. Retaining source locations (the brief's "important improvement")

Before Phase 3 a PDF kept page numbers per passage, but chunking ignored them. A ~120-word search
passage could start on page 3 and run into page 4 and still be cited as `[p. 3]`. Now:

- `offline.build_units` never lets a sentence-unit run across a page break or out of a PDF paragraph;
- `offline.build_chunks` never lets a search passage span two pages, and gives each passage `loc`
  (where it starts), `end_loc` (where it ends) and `page`;
- both vector stores (Qdrant and the SQLite fallback, the latter migrated in place) keep `page` and
  `end_loc` with each passage, and search results return them.

For media, `loc`/`end_loc` are timestamps (`[0:36]`…`[1:12]`), so a chat citation names a span, not
just a starting point.

## 6. Stored per lesson

New column `lessons.source_meta` (JSON), added to existing databases by migration on first start. It
holds everything in §§2–4, plus the file name, SHA-256, `segment_count` and `extracted_at`.
`GET /api/lessons/{id}` returns it whole. The library list returns a small card summary (thumbnail,
duration or page count, channel), which the UI shows on each lesson card and in a **Source details**
panel on the lesson page.

## 7. Verification

**Automated (93 tests, no network or language models needed).**
[`tests/test_ingestion.py`](../../tests/test_ingestion.py) adds 19. Media files are generated with
PyAV and PDFs with fpdf2 and Pillow. Whisper is replaced by a fake that also asserts it received
16 kHz mono audio. **OCR is the real engine.** YouTube's four network boundaries are faked; an
autouse fixture makes YouTube unreachable in every other test, so no test can reach the network by
accident.

| Area | Tests |
|---|---|
| Media | contents-based validation: MP4, MKV, MP3, WAV, M4A and AVI accepted; a renamed `.exe` (as `.mp4`) and a silent `.mov`/`.mp4` refused; 16 kHz mono extraction; video upload end to end with metadata, timestamps and live status stages; refusal leaves nothing stored |
| PDF | paragraphs with page, block and in-page bbox; mixed text + scanned PDF read with real OCR (≥ 0.8 confidence, page 2 only); locked, fake and binary files refused at upload; PDF title used as the lesson title |
| Locations | passages never cross pages; `end_loc` on timed passages; a Phase 2 database gains `source_meta` |
| YouTube | caption-track ranking; preview with metadata, chapters and caption plan; removed / live / private refused; full metadata stored; foreign captions translated; Whisper fallback; unreachable YouTube fails with a reason; yt-dlp errors as sentences |

Two tests were checked by breaking the code they guard (page-safe chunking, upload validation) and
confirming that they fail.

**Live, on the real multi-process platform** (ports 8200–8205, real Whisper `base`, real RapidOCR,
real `qwen3-embedding:0.6b`, the real CSP, Chromium):

| Check | Result |
|---|---|
| 49-second spoken lecture as MP4 (H.264 + AAC) | ready in 15 s; status went *Extracting the audio track* → *Transcribing… (9%)* → indexing → ready; language `en` (100%); clicking `0:13` seeks the player to 13.0 s |
| Renamed executable uploaded as `lecture.mov` | refused at once: *"this file is not a playable audio or video file"* |
| 3-page PDF, page 3 a scanned image | ready in 11 s; *"Page 3 of 3 is scanned — reading it with OCR"*; page 3 marked OCR 99%; the chat answer about heat engines cites `p. 3` |
| YouTube from this network (YouTube is blocked here) | preview in 1.4 s says it can't reach YouTube and offers to add anyway; the lesson then fails with *"its captions couldn't be checked, and could not download the audio because YouTube couldn't be reached or refused the download."* |
| Phone width (390 px) | no horizontal scrolling on the library, PDF or video pages |
| Copy of the real installation (2 video lessons from Phase 2) | `source_meta` added; both lessons open and their encrypted videos still stream; re-index stored 15 passages; answers cite timestamps |

The live run found two problems, both fixed: yt-dlp's raw error text reached the user, and
thumbnails that can't load showed as broken images (they're now removed).

## 8. Limitations

- **YouTube was not exercised live**: this development network blocks it. Every YouTube step is
  covered with faked network boundaries, and the real failure path was run live. A first run on an
  open network is still owed.
- RapidOCR's bundled models read Latin and Chinese scripts. Other scripts need other PP-OCR models.
- OCR'd text has no reading-order analysis beyond top-to-bottom. Two-column scans may interleave
  columns within a paragraph.
- A YouTube video's chapters are stored and shown but don't yet seed the study kit's chapters.
- Whisper `base` on CPU runs at roughly 9× real time on this PC; a 1-hour lecture takes about
  7 minutes to transcribe.
