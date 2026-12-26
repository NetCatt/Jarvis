# Mike Ross v2: faster voice, deep thinking, web research, typed chat, Pinterest taste, coding architect, background workers

## ELI5
Mike already hears you, thinks with Groq in the cloud, and talks back. Today he waits for the whole answer before speaking, sends all 40 tool descriptions on every request, and cannot read anything on the web (his web tool only opens a browser tab). This plan makes him start speaking after the first sentence, skip the cloud entirely for simple commands, and switch into a "deep think" gear that searches and reads the web before answering hard questions. You also get a small chat page in your browser, so you can type to the same Mike with the same memory. He links to your Pinterest (the Allow-button way, no image downloads) and learns your taste from your fashion, furniture, web design and lamp boards. For coding, he plans the work and hands it to Claude Code, then watches it and reports back. Background helpers do slow jobs (research, Pinterest sync, repo watching) at low priority, so they never make his voice laggy. Everyday reasoning runs on your laptop, on a faster engine with a short thinking budget, so there are no credits to count. Free cloud models step in only for web research, "think really hard" questions, or when the local brain fails. Everything is free.

## Before → after
- Before: you finish talking, then wait for Groq's full reply (often 2-6 s), then hear it, and every question uses up a daily cloud cap. After: commands like "pause music" are near-instant; questions are reasoned on the laptop with no cap and start being spoken after about 4-8 s of thinking (target, measured in Phase 0), with a short "let me think" while waiting.
- Before: "search for X" opens Google in a browser. After: Mike searches, reads 2-4 pages, and answers out loud with sources on request.
- Before: voice only. After: voice plus a typed chat page at `http://127.0.0.1:<port>` sharing the same memory.
- Before: no idea what you like. After: a short taste profile from your Pinterest boards, used for "recommend me..." questions.
- Before: `dispatch_coding_agent` fires a task and returns. After: Mike writes a spec first, dispatches, watches progress, and tells you when it is done or stuck.
- Before: one autonomy thread checks git every 90 s. After: a small worker system with heartbeats, a job queue, and an inbox Mike reads when you are not talking.

## Why it matters
Talking was the whole appeal, and today a long wait after every sentence kills that. Free-tier Groq limits are per day, so wasting tokens on tool lists for "pause music" eats the budget that hard questions need. Your main work is computer vision and web apps, and Mike cannot help with either until he can read docs, papers and repos and hand real coding to a strong agent.

## What caused this work
You asked for: Pinterest linking for taste and recommendations; better reasoning ("like Ultron") without paying; faster, more real-time feel; online research (web, GitHub, videos); background workers with a main agent watching them; a typed option; coding intelligence for production web apps; computer-vision planning knowledge. Constraints you set: free only, Mike Ross personality stays, voice stays primary, no Pinterest image downloads.

## Big decisions
1. **Everyday reasoning runs locally; free cloud is a boost (your choice).** Pick: the local brain answers every non-command question with a short thinking budget (about 150 thinking tokens; about 600 for "think hard"). Free cloud (Groq models in rotation, then Gemini Flash-Lite, then OpenRouter `:free`) is used only for web research, "think really hard", or when the local brain errors or has not started answering after 15 s. Why: you want reasoning without counting credits; very hard questions still get a strong model for free.
2. **Speed comes from a CPU speed stack plus streaming.** Pick: the bundled llama-server's AVX-512 kernels and n-gram speculation first, `ik_llama.cpp` (a CPU-tuned fork) only if Phase 0 shows the bundled one misses the target, Q4_0 or IQ4_NL models, `-t 2`, prompt caching, and stream answers into sentence-sized speech. A semantic router (`model2vec`, already installed, NumPy-only) catches common commands with no model at all. Why: on this laptop token speed is limited by memory bandwidth (2x4 GB DDR4 at 2667 MT/s), so fewer bytes per word, more words per pass and less thinking are the only real levers.
3. **Typed chat is a local web page, not a desktop window.** Pick: a page served by Mike's own process at `127.0.0.1`, protected by a secret token. Why: streaming text, code blocks and tool traces are easy in a browser; no new GUI toolkit.
4. **Pinterest reads text only.** Pick: OAuth app (Trial access), read board names, pin titles, descriptions, alt text, link domains and dominant colours for the boards fashion, furniture, web design inspo and lamps; one full-account pass once for a general "who you are" profile. Why: you do not want image downloads, and alt text already describes the images.
5. **Coding is delegated.** Pick: Mike plans with the deep-think gear, then hands the spec to Claude Code through the existing `dispatch_coding_agent`. Why: no free model on this machine writes production e-commerce code; Claude Code does, on the account you already use.
6. **Knowledge pack uses the search you already have.** Pick: store fetched docs as text in the existing SQLite FTS5 index (what memory recall already uses), not a vector database. Why: no new dependency, already proven in this repo.
7. **Workers are separate low-priority processes sharing one SQLite file.** Pick: a hand-rolled `jobs` table, heartbeats, an inbox, and `psutil` priority and CPU affinity; no Redis, Celery or agent framework. Why: 7.7 GB RAM and 2 cores; heavy frameworks cost more than they give.
8. **The engine and model are picked by measurement.** Pick: Phase 0 benchmarks mainline llama.cpp vs `ik_llama.cpp` (and optionally `bitnet.cpp` with Falcon3-7B/10B 1.58-bit) across LFM2.5-1.2B-Thinking, SmallThinker-4B-A0.6B, LFM2.5-2.6B and today's Qwen3-1.7B; the winner is the fastest one that answers a fixed 20-question reasoning set at least as well as Qwen3-1.7B. Why: nobody has published speeds for this exact chip.
9. **Bigger outcome (recommended off):** Mike as a standing CV research partner: a nightly worker reads new CV papers and repos matched to your active projects and leaves a 3-item morning brief, plus one-command prototype scaffolds. Needs everything in this plan plus a project-interest profile; worth revisiting after a month of use.

## Implementation plan
Mike feels slow because `brain.converse()` returns only a finished string, and `main.py` hands it to `speak_async()` in one piece. He is also on a tight free budget: Groq's free tier is 100 requests a day and 8,000 tokens a minute per model, and every call sends all 40 tool schemas. The one idea: **make the brain yield sentences as they arrive, and send the cloud only what the turn needs.** Added parts: a streaming converse path with a provider rotation and a daily budget counter, four research tools, a small local web chat server, a Pinterest connector and taste profile, a spec-then-dispatch "architect" step, and a worker process with a jobs/inbox table. Deleted parts: `tools/web_dispatch.py` becomes a thin wrapper over the new search tool; `autonomy/engine.py`'s git polling moves into a worker; the stubbed `memory/embeddings.py` gets its real `model2vec` code back for the router only. Each phase ships on its own and keeps the 114 passing tests green. New code follows the repo rule of no comments and no docstrings (`tests/test_lead_reasoning_m3.py`).

### Day one
What you will actually do with Mike, how often, and which phase first makes it work on this laptop.

| Action | Frequency | Source | Feature | Route | First build | Check |
|---|---|---|---|---|---|---|
| "Mike, pause / next / volume up" | many times a day | voice | instant commands | `_try_fast_action`, then router | Phase 1 | runs in under 300 ms, with no model call in `events` |
| Ask an everyday question ("why is my YOLO overfitting?") | 10-30 a day | voice | local reasoning | local brain, streamed into speech | Phase 1 (model from Phase 0) | first spoken sentence within the Phase 0 target, no cloud row in `provider_usage` |
| "Think really hard / research X" | a few a day | voice or chat | deep think + web | cloud boost + `web_search`/`read_url` | Phase 2 | answer names its sources on request; a cloud row is logged |
| Type a long question or paste code | daily | chat page | typed chat | `/api/chat`, then `converse_stream` | Phase 3 | streams in the page; shows up in voice memory |
| "Plan me a store with Stripe" then "go" | weekly | voice | architect mode | spec, then approval, then `dispatch_coding_agent` | Phase 4 | spec file exists; nothing runs before "go" |
| "What does the OpenVINO doc say about INT4?" | weekly | voice or chat | knowledge pack | `knowledge_search` | Phase 5 | answer quotes the stored doc |
| "Recommend me a lamp" | weekly | voice | Pinterest taste | `recommend`, using the taste profile and web search | Phase 6 (after Pinterest approves your app) | top 5 each explained against your lamp board |
| Hear "your build finished" or "tests failing" | when it happens | spoken | workers | `dispatch_watch` job, then inbox | Phase 7 | spoken only when you are not talking |

### Phase 0: pick the local brain by measurement (no behaviour change)
1. **No installs first (your disk is tight).** The bundled `tools/bin/llama-server.exe` (build 12547) already ships `ggml-cpu-icelake.dll`, the AVX-512 kernels for Tiger Lake, which load automatically. It also has n-gram speculation (`--spec-type ngram-mod`, `ngram-simple`) and the per-request `thinking_budget_tokens`. Phase 0 benchmarks it first.
2. **Only if it misses the target,** get `ik_llama.cpp` (MIT; no prebuilt Windows binaries, its one release has no files) without Visual Studio. Either build it on GitHub Actions in your own fork (0 GB locally), or with the portable w64devkit compiler (about 0.3-0.5 GB, deleted after; MinGW support unverified). Binaries go to `tools/bin/ik/`. Visual Studio Build Tools (7-9 GB) is the last resort and needs your OK.
3. **Download** GGUFs into `models/` (git-ignored, about 5 GB total): `LiquidAI/LFM2.5-1.2B-Thinking-GGUF` Q4_0, SmallThinker-4B-A0.6B-Instruct Q4_0, `LiquidAI/LFM2.5-2.6B-GGUF` Q4_0, plus a Q4_0 of the current Qwen3-1.7B. Optional: `bitnet.cpp` with Falcon3-7B-Instruct-1.58bit.
4. **`scripts/bench_brain.py`**:
   - Each engine x model x thread setting (`-t 2` and `-t 4`) runs a fixed 20-question set: 10 everyday reasoning, 5 CV, 5 coding-planning. Prompts go through llama-server's chat API with the real Mike system prompt and caching on.
   - Per run it records: time to first spoken sentence, words per second, thinking tokens used, and peak RAM.
   - Answers are scored against a short expected-points list in `scripts/bench_questions.json`.
   - Also tries n-gram self-speculation on and off.
   - Writes `data/bench.json` and prints a ranked table.
5. **Pick rule:** the fastest setup whose score is at least Qwen3-1.7B's and whose peak RAM is under 2.5 GB. Its engine, model and flags go into `.env` (`LOCAL_BRAIN_ENGINE`, `LOCAL_BRAIN_MODEL_PATH`, `LOCAL_BRAIN_FLAGS`).
- Failures: the build fails or AVX-512 is not detected, so use the mainline `llama-server.exe` with the best model; a model architecture is unsupported by an engine, so mark that pair skipped.
- Test: the script runs with no models and reports "skipped" instead of crashing; the pick rule picks correctly on a fixture `bench.json`.

### Phase 1: speed (voice feels live)
1. **One streaming chat client for local and cloud.** `brain._chat_stream(base_url, model, ...)` posts with `"stream": true` over one shared `httpx.Client` (already installed; keeps cloud TLS warm). The same function serves the local llama-server and Groq, Gemini and OpenRouter, since all of them speak the OpenAI-style chat API.
   - It parses server-sent-event chunks (SSE deltas). Answer text goes to a sentence splitter; tool-call pieces are collected until complete.
   - The local server's thinking text is kept out of speech and shown on the chat page.
   - Timeouts count per chunk instead of per call (first chunk within 15 s locally or 4 s in the cloud, then at most 8 s between chunks). Long answers stop hitting today's fixed 6 s timeout.
2. **`brain.converse_stream(session_id, text)`** generator yields sentences; `converse()` stays and joins them, so every existing caller and test still works.
3. **Speech queue.** `audio/tts.py` gains `speak_stream(iterable)`: speaks sentence one alone (fastest first sound), then joins the rest into ~300-character chunks (fewer Fish Audio requests). `stop_speaking()` drains the queue. `main.py` switches its conversational call to `speak_stream(converse_stream(...))`.
4. **Router (extends `_try_fast_action`, does not replace it).** Restore `memory/embeddings.py` from commit `05e3ffb` (`model2vec` `potion-base-8M`, NumPy only, already in `requirements.txt`). Add `brain._route(text)`: cosine match against ~10 example phrases per argument-free intent (pause, next, previous, volume up/down, now playing, agenda, list timers). Above 0.82 it calls the tool; else it returns the **8 most relevant tool schemas** for the LLM call instead of all 40. Recall stays on FTS5.
5. **Prompt order for caching.** `lead/prompts.build_lead_prompt` puts the fixed persona and rules first and the date, facts, recall snippets and tasks last, so llama-server's `cache_prompt` reuses the prefix offline.
6. **Local brain becomes the default talker.**
   - `local_brain.start_local_server()` launches the Phase 0 winner with its flags: threads, Q4_0 or IQ4_NL, caching, n-gram speculation if it won, and `--mlock`.
   - `brain.converse_stream()` sends every non-command turn to it with streaming on.
   - Thinking budget is set per request: about 150 tokens normally, about 600 when you say "think hard". Typed questions get the larger budget because nobody is waiting on speech.
   - The local server stays loaded all the time, so there is no cold start.
   - The separate vision model loads only when the camera or screen tools are used, to free RAM.
7. **Filler line.** If no sentence arrives within 1.2 s, speak one short pre-written line ("Let me think."), at most once per turn. The chat page shows the live thinking text instead.
- Failures: stream drops mid-answer, so speak what arrived and add "I lost the connection there"; tool call arrives after text, so finish the text and then run the tool; router false positive (wrong command fires), so keep the threshold high and log every routed hit to `events` for tuning.
- Tests: SSE parser on recorded fixtures (text only, tool call only, mixed, cut-off); sentence splitter (abbreviations like "e.g.", decimals, code); `converse()` output equals joined `converse_stream()` output; router fires on paraphrases and refuses look-alikes ("pause, what's the capital of France"); `stop_speaking()` empties the queue.

### Phase 2: deep think + research (the "Ultron" gear)
1. **Cloud boost with a budget.** The local brain handles talk. The cloud is used only for:
   - deep think and research turns,
   - local errors,
   - no first sentence after 15 s.

   A new `provider_usage` table in the existing SQLite file records `(day, provider, model, requests, tokens)`. Cloud order: Groq `qwen/qwen3.8-27b` → Groq `openai/gpt-oss-120b` → Groq `openai/gpt-oss-20b` → Gemini Flash-Lite → OpenRouter `:free`. If all are capped, the local brain answers with the larger thinking budget. Each Groq model has its own 100/day and 8K/min, so three models give ~300 calls a day. A 429 marks that model cooled down until the reset time the header gives. OpenRouter's real cap is read from `GET /api/v1/key` at startup.
2. **Deep-think trigger.** Phrases ("think hard", "really think", "research", "deep dive") or any typed question over 25 words. Deep think uses `reasoning_effort=high`, up to 6 tool steps, and handles **all** returned tool calls (today only `tool_calls[0]` runs and the rest are silently dropped).
3. **Research tools** in new `tools/research.py`:
   - `web_search(query, n=5)`: `ddgs` (MIT, maintained, no key), 10-minute cache, backoff on `RatelimitException`.
   - `read_url(url)`: `https://r.jina.ai/<url>` (20 requests/min without a key), trimmed to 6,000 characters; falls back to a plain fetch plus tag stripping.
   - `github_search(query, kind="repos"|"code")`: `gh search` if `gh` is logged in, else the REST API.
   - `arxiv_search(query)`: arXiv's public Atom API.
   - `youtube_transcript(url)`: `youtube-transcript-api`.
   - `tools/web_dispatch.py` keeps its name and signature but calls `web_search` first and opens the browser only if asked.
4. **Spoken answers stay short.** Deep think speaks a 2-4 sentence answer and offers "want the details?"; the full answer with sources goes to the chat page.
- Failures: all providers exhausted, so the local model answers and Mike says he is offline-limited; search blocked, so try Jina search then say so; a page is huge or not text, so trim or skip.
- Tests: rotation skips a cooled-down model and resets at day change; budget row increments; all tool calls in one reply run; each research tool against recorded responses (no live network in tests).

### Phase 3: typed chat page
- New `ui/chat_server.py` on Python's standard `http.server.ThreadingHTTPServer` (no new dependency), bound to `127.0.0.1` only, started from `main.py` when `CHAT_UI=1`.
- `GET /` serves one HTML file (`ui/chat.html`: message list, input box, "also speak" toggle, a tool-trace line per step, a deep-think switch). `POST /api/chat` streams sentences back as server-sent events from the same `converse_stream()` and the same `VOICE_SESSION_ID`, so voice and typing share memory.
- **Security:** Mike can run terminal commands and control the PC, and any website you visit can try to send requests to localhost. So every request must carry a random token created at startup (opened as `http://127.0.0.1:<port>/?t=<token>`), the `Host` header must be `127.0.0.1:<port>`, and cross-origin requests are refused. Phone access stays off.
- What you see: empty state says "Type or hold the mic"; while thinking, a pulsing line names the current step; errors show the plain reason ("Groq daily limit reached, using Gemini").
- Tests: missing or wrong token gives 403; wrong Host gives 403; a streamed chat reaches `[DONE]`; typed turns appear in voice memory.

### Phase 4: architect mode (coding)
- New tool `plan_and_dispatch(goal, repo_path)`: deep think researches and writes `docs/specs/<slug>.md` in the target repo (goal, stack, pages, data model, payments, tests, out of scope), reads you a 4-line summary, and waits for "go". On "go" it calls the existing `dispatch_coding_agent` with the spec path and the gstack skills (`/autoplan`, then build, then `/review`).
- A worker job (Phase 6) polls the dispatched run's log and git status every 2 minutes and drops progress lines into the inbox. Mike speaks only "done", "blocked" or "tests failing".
- E-commerce blueprint and CV planning template live as two Markdown files in `lead/templates/` that the spec writer must fill in: CV covers task type, data and labels, model options with trade-offs, metrics (mAP, IDF1, latency), and target hardware.
- Failures: dispatch times out (`AGENT_DISPATCH_TIMEOUT_SEC=180` is too short for a build), so the worker runs it detached and tracks it; spec rejected, so revise on voice feedback.
- Tests: spec file has every template heading; nothing dispatches without an explicit approval row.

### Phase 5: knowledge pack (CV and web)
- `scripts/build_knowledge.py` fetches a fixed list of doc pages (Ultralytics, OpenCV, ONNX Runtime, OpenVINO, Next.js, Stripe) through `read_url` and stores them in a new FTS5 table `knowledge_fts` in the same SQLite file, plus your own repos' READMEs and `docs/`. A `knowledge_search(query)` tool reads it. The list lives in `lead/knowledge_sources.txt`, so you can add sources.
- Tests: build with recorded pages; search returns the right chunk.

### Phase 6: Pinterest taste (after your app is approved)
- **Setup (you):** create an app at developers.pinterest.com with redirect `http://127.0.0.1:8890/callback`; add a privacy-policy URL (a one-page GitHub Pages site is free); request Trial access. Your Business account reading its own boards needs no extra approval (Pinterest, Sept 2026 policy).
- `auth_setup.py` gains a `pinterest` step: OAuth with scopes `user_accounts:read boards:read pins:read` (add `boards:read_secret pins:read_secret` only if secret boards should count), and tokens saved in `data/pinterest_token.json` (already git-ignored).
- `tools/pinterest.py`: `GET /v5/boards`, then `GET /v5/boards/{id}/pins?page_size=250`; keeps only text fields (`title`, `description`, `alt_text`, `link` domain, `dominant_color`, `board_section_id`, `created_at`, `is_product`). No image is downloaded or stored.
- Two profiles, written by the deep-think model and stored in the existing `facts` table:
  1. **Taste profile**, from the focus boards fashion, furniture, web design inspo and lamps (board names matched by keyword and confirmed on first run). About 300 words, one section per board.
  2. **Personality sketch**, from one pass over every board, then kept. Only board names, counts and a sample of 20 pin titles per board go to the cloud model.
- `recommend(category, budget="")` tool: taste profile plus `web_search` queries, then the LLM ranks the top 5 against the profile and explains each in one line.
- Refresh: the worker re-syncs the focus boards weekly (about 20-50 API calls, well under Trial's 1,000 a day); "check my Pinterest" forces it.
- Failures: 403 `PINNER_DATA_ACCESS_DENIED` is not retried and Mike says the account must be Business; token expiry triggers a refresh-token refresh; a board renamed means re-confirm the match.
- Tests: pin parser on the documented response shape; no image URL is ever fetched (assert no request goes to `i.pinimg.com`); 403 handling; profile stored in `facts`.

### Phase 7: workers and supervisor
- New `workers/runner.py`: one separate low-priority process (`psutil` `BELOW_NORMAL_PRIORITY_CLASS`, CPU affinity to logical cores 2-3) that runs jobs one at a time. One process, not one per worker, because RAM is the scarcest resource.
- New tables in the existing SQLite (WAL): `jobs(id, kind, payload, state, run_after, tries)`, `heartbeats(worker, ts, state, rss_mb)`, `inbox(id, topic, summary, priority, source, created, consumed)`, `events(ts, kind, payload)`, `approvals(id, action, payload, state)`, `control(key, value)`.
- Job kinds: `repo_monitor` (moves the git check out of `autonomy/engine.py`, which keeps its speaking and HUD role and now reads the inbox), `pinterest_sync`, `research_digest`, `dispatch_watch`, `memory_upkeep`.
- Rules: `main.py` sets `control.pause=1` while you speak or Mike talks, and the runner checks between steps; the supervisor thread in `main.py` restarts the runner if its heartbeat is older than 60 s (backoff 2^n s, at most 10 min) and kills it if free RAM drops under 1.2 GB; anything with an outside effect (posting, pushing, buying, sending) writes an `approvals` row and waits for your "yes".
- Tests: a job is claimed exactly once; pause stops new steps; stale heartbeat triggers restart; approval-gated job does not run unapproved.

### Optional (recommended off this round)
- Smart Turn v3.2 end-of-speech model and barge-in with echo cancellation: both need `onnxruntime`, which `AGENTS.md` bans in the main process; they would run as a subprocess like `tools/camera_worker.py`. Worth it after Phase 1 if cut-offs still annoy you.
- Telegram typing from the phone.
- A 1.58-bit 7-10B model via `bitnet.cpp` as a second "knowledge" brain, if Phase 0 shows it beats the winner on the CV and coding questions.

### Prior art & build-vs-reuse
**Q1, what exists.** Here: `_try_fast_action` keyword router, FTS5 recall, `dispatch_coding_agent`, Fish Audio PCM streaming, `autonomy/engine.py`, an OAuth pattern in `auth_setup.py`, and `model2vec` code in git history. Outside, for local speed: ik_llama.cpp (CPU-tuned llama.cpp fork), bitnet.cpp (1.58-bit models), T-MAC (lookup-table kernels), PowerInfer (sparse-activation engine) and its SmallThinker models, llamafile (single-file packaging). Outside, other: Pipecat and RealtimeTTS (streaming voice pipelines), semantic-router (embedding intent routing), ddgs, Jina Reader, Pinterest API v5, huey/persist-queue (SQLite queues), LangGraph/Letta (agent and memory frameworks), gstack (planning and review skills).
**Q2, dispositions.**
- Pipecat / RealtimeTTS: **adapt** the sentence-splitting and interruption ideas, not the libraries (a new pipeline framework would replace working audio code; BSD/MIT).
- semantic-router: **skip**, build 40 lines on `model2vec` (MIT, already installed).
- ddgs: **reuse** (MIT, release Oct 2026, one maintainer, so a fallback is needed).
- Jina Reader: **reuse** as a remote service (free 20 requests/min, non-commercial; sends URLs to Jina).
- Pinterest API v5: **reuse** (official; Trial allows reading boards and pins).
- huey / persist-queue: **skip**, a 6-table hand-rolled queue in the existing SQLite (huey's process workers do not run on Windows).
- LangGraph / Letta / CrewAI: **skip** (RAM and dependency weight); copy the approval-interrupt and memory-consolidation ideas.
- gstack: **reuse** for planning and review (MIT, installed).
- ik_llama.cpp: **reuse** as a drop-in engine, if Phase 0 shows it is faster. It keeps the llama-server API and GGUF files. It is a fork that has diverged from upstream, so mainline `llama-server.exe` stays as the fallback. MIT on its default branch.
- bitnet.cpp: **adapt**, optional benchmark only. Its models are not reasoning-tuned.
- T-MAC: **skip**. Its README warns that most older x86 laptops lack the memory bandwidth, and it needs a TVM build.
- PowerInfer engine: **skip**. Its gains come from a GPU-CPU split, and this laptop has no usable GPU. Reuse its SmallThinker model instead.
- llamafile: **skip**. It is packaging, with no speed gain over llama.cpp.
**Q3, strongest evidence against.** Groq's free tier is only 100 requests a day per model, so a chatty day could exhaust all three Groq models and fall to slower or weaker providers; the rotation softens it but does not remove it. Free services also change terms with little warning (Pinterest did in Sept 2026, Cerebras ended its free tier in 2026).
**Q4, what the research changed.**

| Decision | Changed (yes/no) | Origin | Note |
|---|---|---|---|
| Groq as sole talk brain | yes | external primary source | Groq rate-limit page: 100 RPD and 8K TPM per model, so rotation across 3 Groq models plus Gemini and OpenRouter |
| Default brain location | yes | brief/baseline | Owner chose local-first with the speed stack; cloud becomes a boost for research and hard questions |
| Local engine | yes | external primary source | ik_llama.cpp README: CPU-focused fork with AVX-512 kernels and self-speculation, so it is benchmarked against mainline |
| T-MAC / PowerInfer engines | no | external primary source | Unchanged (justified): READMEs show weak x86-laptop fit (T-MAC bandwidth note) and GPU dependence (PowerInfer) |
| Router purpose | yes | internal peer/code audit | `_try_fast_action` already handles keyword commands; router now mainly trims tool schemas to fit 8K TPM |
| Pinterest needs extra approval | yes | external primary source | Pinterest community policy: authorizing Business account reads its own boards and pins without extra approval |
| Pinterest reads text only | no | brief/baseline | Unchanged (justified): pin spec lists `alt_text`, `description`, `title`, `link`, `dominant_color`, enough without images |
| Memory search method | yes | internal peer/code audit | embeddings were stubbed on purpose in `c9b0e8d`; recall stays FTS5, `model2vec` only for routing |
| Gemini as failover | no | external primary source | Unchanged (justified): Gemini page sets limits per project in AI Studio; exact free RPD is read at runtime |
| Queue library | no | engineering judgment | Unchanged (justified): hand-rolled SQLite queue fits the existing WAL store |

External decision shifts: 3
**Q5, where I stopped.** Two passes. Calls: 13 (0 search, 4 verification, 9 substantive, 0 failed), plus one local check of RAM channels.
- Changed a decision: Groq rate limits, Pinterest access policy, ik_llama.cpp README.
- Only confirmed: Pinterest access tiers, Pinterest board-pins spec, Gemini rate-limit page, ddgs PyPI, OpenRouter limits page, model2vec repo, BitNet, T-MAC, PowerInfer and llamafile READMEs. Earlier worker research (four background agents in this session) supplied leads, not sources. Invariance check: would another pass flip a disposition, license constraint or architectural fork? no, because the remaining unknowns (Gemini free RPD, OpenRouter daily cap, local model speeds) are measured at runtime and only reorder fallbacks.

| Candidate | Kind | Claim Status | URL | HTTP | Cited As Spec | API Fields |
|---|---|---|---|---|---|---|
| Pinterest PINNER_DATA_ACCESS_DENIED notice | spec_or_doc | verified_live | https://community.pinterest.biz/t/understanding-the-pinner-data-access-denied-access-error/51738 | 200 | yes | - |
| Pinterest access tiers | spec_or_doc | verified_live | https://developers.pinterest.com/docs/key-concepts/access-tiers/ | 200 | yes | - |
| Pinterest list board pins | spec_or_doc | verified_live | https://developers.pinterest.com/docs/api/v5/boards-list_pins/ | 200 | yes | - |
| Groq rate limits | spec_or_doc | verified_live | https://console.groq.com/docs/rate-limits | 200 | yes | - |
| Gemini rate limits | spec_or_doc | verified_live | https://ai.google.dev/gemini-api/docs/rate-limits | 200 | yes | - |
| OpenRouter limits | spec_or_doc | verified_live | https://openrouter.ai/docs/api-reference/limits | 200 | yes | - |
| ddgs | spec_or_doc | verified_live | https://pypi.org/project/ddgs/ | 200 | no | license=MIT version=9.16.1 |
| model2vec | repo_license | verified_live | https://github.com/MinishLab/model2vec | 200 | no | default_branch=main license.spdx_id=MIT archived=false |
| ik_llama.cpp | repo_license | verified_live | https://github.com/ikawrakow/ik_llama.cpp | 200 | no | default_branch=main license.spdx_id=MIT archived=false |
| bitnet.cpp | spec_or_doc | verified_live | https://github.com/microsoft/BitNet | 200 | no | - |
| T-MAC | spec_or_doc | verified_live | https://github.com/microsoft/T-MAC | 200 | no | - |
| PowerInfer | spec_or_doc | verified_live | https://github.com/SJTU-IPADS/PowerInfer | 200 | no | - |
| llamafile | spec_or_doc | verified_live | https://github.com/mozilla-ai/llamafile | 200 | no | - |

### Alternatives
- **Cloud-first, local as fallback** (the first draft). Rejected by you: you want reasoning without thinking about caps.
- **Local only, never cloud.** Rejected: very hard questions and research would get weaker answers for no money saved, since the cloud tier is free.
- **A bigger local model (4B+ dense).** Rejected: it generates about 4-8 words a second here, which is too slow for voice. The speed stack plus a fast thinking model wins.
- **T-MAC or the PowerInfer engine.** Rejected: weak fit for x86 laptops without a GPU, per their own READMEs.
- **Gemini with Google Search grounding as the research engine.** Kept as a later option: its free-tier allowance is not published on the docs page, while ddgs plus Jina is free and verified.
- **Desktop window (Tkinter) for typing.** Rejected: harder to stream rich text and code; the web page reuses the browser.
- **One process per worker.** Rejected: each Python process costs tens of MB, and RAM is the bottleneck.
- **Downloading pin images and embedding them.** Rejected by you; alt text covers most of the value.

### Trade-offs
- More moving parts: about 8 new files and 6 new tables. Each phase is independent, so you can stop after any one.
- Local reasoning means waiting about 4-8 s per question (target), and answers on very hard questions are weaker unless you say "think really hard", which uses the cloud.
- Models add about 5 GB on D:. No compiler is installed unless the bundled engine misses the target; then ik_llama.cpp is built on GitHub Actions (0 GB) or with w64devkit (about 0.5 GB).
- Spoken answers in deep think are shortened, and full detail lives on the chat page.
- Free providers can throttle on a busy day; Mike gets slower or simpler rather than failing silently.
- Jina Reader and the cloud LLMs see the URLs and text Mike reads or sends; Pinterest text goes to the deep-think provider once per refresh.

### What can't be undone
- **Data sent to outside services stays sent:** Pinterest board names and pin text go to the cloud model when profiles are built; pages Mike reads pass through Jina; questions go to Groq, Gemini or OpenRouter. Reverting the code does not recall them.
- **Pinterest grant:** you authorize an app; revoke it in Pinterest settings if you stop.
- **Dispatched coding runs** change other repos; they run only after your spoken "go" and the existing permission mode, and the repo's git history keeps them reversible.
- **No money:** every service in the plan is free and nothing asks for a card. Claude Code runs on your subscription, so dispatched coding adds no cost.
- **Disk:** the models take about 5 GB on D: (17 GB free) and can be deleted. No Visual Studio install is planned.

### What's still uncertain
- Gemini's free requests per day for Flash-Lite on your project (visible in AI Studio).
- OpenRouter's free daily cap for your key (read at runtime).
- How long Pinterest Trial approval takes for your app; Phase 6 waits on it.
- Real speeds of the local candidates on this i3, and whether the 4-8 s target is reachable. Phase 0 measures them; if no setup reaches it, you choose between waiting longer and more cloud.
- Whether the bundled engine reaches the target without ik_llama.cpp; if not, whether ik_llama.cpp builds with w64devkit or on GitHub Actions for Windows.
- Whether llama.cpp-family engines support the SmallThinker and LFM2.5 architectures in the versions built.
- Whether Fish Audio's per-request latency makes sentence-one-alone worth it; Phase 0 measures first-sound time both ways.

## Review record
- No other model read this plan: no model from another family is set up here (codex CLI not on PATH; OPENAI_API_KEY is not set). The writing agent did the thinking in one pass. Run: `.gstack/tmp/autoplan/20261226-012041`.
- Revision 2 (owner request): reasoning moved local-first with a CPU speed stack (ik_llama.cpp, Q4_0, self-speculation, prompt cache, thinking budgets) chosen by Phase 0 benchmarks; cloud is now a boost. Five more engine READMEs and the RAM layout were checked.

## Build status (2026-12-26)

### Phase 0 results (this laptop, sandboxed 20-question set; leaked thinking scores as a fail)

| Setup | First spoken sentence, median / p90 | Score | Leaks | RAM |
|---|---|---|---|---|
| Qwen3-1.7B Q4_K_M, q8 KV, flash-attn, thinking ~150 (old default) | 18.6 s | n/a | 0 | 2.2 GB |
| **Qwen3-1.7B Q4_0, f16 KV, no flash-attn, thinking off (new default)** | **4.2 s / 6.5 s** | **0.66** | 0 | 2.1 GB |
| Qwen3-1.7B Q4_0, thinking 80 | 20.6 s / 35 s | 0.42 | 0 | 2.4 GB |
| SmallThinker-4B-A0.6B Q4_0, no thinking | 2.3 s / 9 s | 0.43 | 0 | 2.6 GB |
| LFM2.5-1.2B-Thinking Q4_0, thinking 0 / 40 / 80 | 6.5 / 8.7 / 10.8 s | n/a | 20 / 15 / 7 of 20 | 1.5 GB |

Other measurements:
- 2 threads write faster than 4 (10.2 vs 7.0 tok/s).
- f16 KV without flash-attn beats q8_0 with flash-attn: new-token reading 41 vs 20 tok/s, writing 8.9 vs 6.1 tok/s, with a cached prompt of about 2,200 tokens.
- The fixed prompt plus tools take 30-90 s to read cold. The saved slot cache (`data/slots/`) restores it in about 4 s.
- Thinking hurt this model: answers got slower and worse because it called unrelated tools.
- LFM2.5 thinking models spill their thinking into the answer when the budget cuts them off, so they are not safe for voice.
- The bundled engine met the 4-8 s target, so ik_llama.cpp was not needed and no compiler was installed.

### Deviations from the plan
- `memory/embeddings.py` was not restored. Its stub is deliberate (recall uses FTS5), and restoring it would change what memory stores. The router loads `model2vec` itself.
- `web_dispatch` keeps its browser behaviour. `web_search` is a separate tool.
- No mic button on the chat page: the voice loop already owns the microphone.
- Pinterest login is a separate script, `scripts/pinterest_auth.py`, because `auth_setup.py` runs the Google login immediately.
- The worker RAM floor is 500 MB, not 1.2 GB. Free RAM is about 1.7 GB before the local brain loads.
- The autonomy loop keeps its git check. It now uses the cache-safe `brain.think`, waits while a turn is running, and speaks inbox items first.
- Extra safety beyond the plan:
  - The streaming path runs the existing safety gate.
  - A direct `dispatch_coding_agent` always asks first.
  - After web content enters a turn, side-effect tools need a spoken "yes".
  - The benchmark replaces every tool with a stand-in.
- The local brain gets only the last 2 history turns and a slim per-turn context (tasks only when relevant, cached 5 min) to keep the prompt cache useful.
