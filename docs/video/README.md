# Videos

| File | What it is | Made by |
|---|---|---|
| [cognitive-companion-demo.mp4](cognitive-companion-demo.mp4) (+ [.srt](cognitive-companion-demo.srt)) | The 2-minute tour of the whole platform (6 Oct 2026). | [`tools/make_demo_video.py`](../../tools/make_demo_video.py) after [`tools/prepare_demo.py`](../../tools/prepare_demo.py) |
| [local-ai-walkthrough.mp4](local-ai-walkthrough.mp4) (+ [.srt](local-ai-walkthrough.srt), [.vtt](local-ai-walkthrough.vtt)) | The local AI before and after fine-tuning, live in the app, then the measured results (19 Oct 2026). | [`tools/make_local_ai_video.py`](../../tools/make_local_ai_video.py) |

## The local AI walkthrough

5.0 min, 1280×720, H.264/AAC, 8.1 MB. The captions are burned in and also in the .srt and .vtt files.

1. **What the local AI does**: cited answers from the student's own material, or a decline when it isn't covered;
   marking; Socratic tutoring (Guide me); chat quizzes.
2. **How it was fine-tuned**: QLoRA of `unsloth/gemma-3-4b-it` on a Kaggle T4; CC BY-SA Wikipedia passages plus
   content written against them (1,821 train / 83 valid / 204 test); test subjects held out; Q4_K_M GGUF.
3. **Before, live**: the app with no `COMPANION_LLM`, so stock `gemma3:4b` answers. The privacy page shows the
   model, then the built-in sample lecture (Introduction to Machine Learning) gets three questions in the Next.js
   chat: one the lecture covers, one it doesn't (attention in transformers), and a Guide me turn.
4. **After, live**: the same lesson, an empty chat and the same three questions with
   `COMPANION_LLM=companion-gemma3:4b-ft2`.
5. **Measured**: the "On the PC" table in [docs/finetune/RESULTS.md](../finetune/RESULTS.md): 204 held-out v2
   test examples through the app's own model client.
6. **Limits**: Socratic tutoring is still the weakest task; ft2 is about 15% slower; the one-epoch ft3 didn't beat
   ft2, so the app keeps ft2.

Every figure is from [docs/finetune/RESULTS.md](../finetune/RESULTS.md). The tool's docstring lists each one with
its results file. The model's thinking time is cut from the picture, and a note gives the real time of each reply.
The live replies are one run each and show single examples. The measured table is the evidence.

The narration is Windows' offline voice "Microsoft Zira Desktop" (System.Speech) at 1.5×, the same voice as the
platform demo. It is synthesised speech.

### Re-recording it

Everything runs on this PC. Working files go to `..\CognitiveCompanion-env\video-work\local-ai`, and the platform
runs on the test ports 8200–8206 with its own data folder, so an instance on 8100–8106 is left alone.

```bat
rem 1. the project's Ollama on 11435, with gemma3:4b, companion-gemma3:4b-ft2 and qwen3-embedding:0.6b
start_ollama.bat

rem 2. a build of the Next.js interface just for the recording
cd web
set COMPANION_WEB_DIST=.next-video
npm run build
cd ..

rem 3. any Python with Playwright (the e2e walkthroughs' too); PLAYWRIGHT_BROWSERS_PATH defaults to ..\netsentry-env\ms-playwright
set PY=..\netsentry\.venv\Scripts\python.exe
%PY% tools\make_local_ai_video.py --prepare       & rem once: demo learner + the built-in sample lecture
%PY% tools\make_local_ai_video.py                 & rem record every scene, once per model
rem    read ..\CognitiveCompanion-env\video-work\local-ai\before\replies.txt and after\replies.txt,
rem    and update LIVE_LINES in the tool so the narration matches what each model said
%PY% tools\make_local_ai_video.py --encode-only   & rem narration, captions, cuts, join -> docs\video\local-ai-walkthrough.*
```

`--only before,after` re-records only the live scenes. `--rehearse` takes screenshots without narration. `--probe`
asks the same questions through the API, with no video. The replies aren't exactly the same from one run to the
next, so look at frames of the result against the narration before committing. Stop the platform and Ollama
afterwards; the tool stops the platform it started, but it leaves Ollama running. The build adds `.next-video` to
`web/tsconfig.json`; undo that with `git checkout -- web/tsconfig.json`, and delete `web/.next-video` when done.
