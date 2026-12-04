# Ping Shield · Reupload Finder (MVP)

Paste a YouTube video link and see which other channels have reuploaded it: full reuploads, Hindi/English dubs, clips and compilations. The owner watches each match, confirms the real copies, and sends the case to Ping Shield.

```
your video ──> transcript + search plan (Claude) ──> YouTube search (title + spoken phrases + translations)
           ──> filter on title/details + thumbnail ──> transcript overlap ──> Claude verdict on top 10 ──> ranked matches
           ──> owner confirms ──> Ping Shield case (saved + emailed)
```

## Try it without any keys

```bash
pip install -r requirements.txt
streamlit run app.py              # then click "See an example (no keys needed)"
python -m reupload_finder --demo  # same example in the terminal
python tests/test_offline.py      # mocked end-to-end tests
```

The example is an invented video with invented copies (`sample/demo_scan.json`).

## Run it on a real video

1. **YouTube key.** In Google Cloud Console, create a project, enable **YouTube Data API v3**, then *APIs & Services > Credentials > Create credentials > API key*. Restrict the key to that API.
2. **Anthropic key.** console.anthropic.com > *Settings > API keys*.
3. Copy `.env.example` to `.env` and paste both keys (for the web app on Streamlit Cloud, use `.streamlit/secrets.toml.example` in the app's Secrets settings, and set `APP_PASSWORD`).
4. Run:

```bash
streamlit run app.py
python -m reupload_finder "https://www.youtube.com/watch?v=VIDEO_ID" --first-platform Instagram --first-date 2026-10-12 --json scan.json
```

Optional keys: `OPENAI_API_KEY` to transcribe an uploaded original file (or `pip install faster-whisper` to do it locally), and the `SMTP_*` + `CASE_EMAIL_TO` settings to email each case to the Ping Shield inbox.

## How a scan works

| Step | What happens | Cost |
|---|---|---|
| 0 | Video details; owner transcript from captions (or Whisper on the uploaded file); Claude writes 4–6 search queries from distinctive spoken phrases + Hindi/English translations | 1 unit, 1 Claude call |
| 1 | YouTube search with the title and each query; owner's own channel removed | 100 units per query |
| 2 | Title/description/tags/duration score + thumbnail perceptual hash (mirror-aware). Loose filter: anything found via a spoken phrase is always kept | 1 unit per 50 videos |
| 3 | Transcript overlap on the ~30 survivors, with matching time ranges ("your 02:10–03:05 = their 00:00–00:55") | none |
| 4 | Claude judges the top 10: copy type, cross-language transcript similarity, one-line explanation | 1 Claude call |
| 5 | Combined score = transcript 50%, thumbnail 30%, details 20% (over the signals switched on). Bands: strong ≥70, possible ≥45 | — |

**Upload dates are never used to filter or score.** They are shown next to each match ("2 days before your YouTube upload · after your Instagram post") so the owner can judge, since many creators publish on other platforms first.

## Costs and limits (estimates)

- **YouTube quota:** a default scan (title + 6 queries) uses about 700–710 units, so the free 10,000/day allows ~14 scans. For a public launch, apply to Google for a quota increase, or lower `--queries`.
- **Claude:** two calls per scan, roughly 5–15k input and 1–2k output tokens with the default model (`claude-sonnet-5-5`, change with `REUPLOAD_MODEL`). Each scan shows its token count in `stats.ai_usage`; check current prices on Anthropic's pricing page.
- **Candidate transcripts** come from the open-source `youtube-transcript-api` library, which reads public captions. It is **unofficial**, can be rate-limited or blocked (especially from cloud servers), and may conflict with YouTube's terms. A missing transcript is treated as "unknown", never as "not a copy"; the thumbnail, details and Claude still score the match. Decide with legal before a public launch.
- **Not real fingerprinting.** Copies with no speech (music, silent compilations) or a new voice *and* new visuals can be missed. Paid tier idea: Pex/Vobile fingerprint API.
- Streamlit Cloud's disk is temporary: cases saved to `cases/` can disappear on restart. Turn on email (SMTP) so the team always gets them.

## Files

- `reupload_finder/youtube.py` – Data API calls (videos, search, channels), quota counter, friendly errors.
- `reupload_finder/transcripts.py` – caption tracks for any public video; Whisper (OpenAI API or local) for uploads.
- `reupload_finder/thumbs.py` – perceptual-hash thumbnail similarity, mirror- and letterbox-aware.
- `reupload_finder/textsim.py` – metadata score; transcript overlap with matching time ranges.
- `reupload_finder/ai.py` – Claude prompts + Pydantic schemas (search plan, verdicts). YouTube text is treated as untrusted data.
- `reupload_finder/pipeline.py` – the 5-step funnel and scoring.
- `reupload_finder/cases.py` – case ID, summary text, JSON save, optional email.
- `app.py` – Streamlit web page (password, scan, match cards with Watch/Confirm, contact form).
- `tests/` – mocked YouTube, transcripts, thumbnails and Claude; `python tests/test_offline.py --write-sample` refreshes the demo.

## Next steps (not in this MVP)

1. **Sign in with Google** so owners prove the channel is theirs and the app can read their own captions officially (`captions.download`).
2. Job queue + scan history, so long scans run in the background and owners get an email when done.
3. Admin case inbox for the Ping Shield team (status, assignee, takedown filed).
4. Embeddings for faster cross-language transcript scoring; Cloud Vision web detection for thumbnails outside YouTube.
5. Paid tier: Pex fingerprint matching across YouTube, Facebook, Instagram and TikTok.
