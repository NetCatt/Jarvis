# Mike v2 live fix: answer questions directly, keep private things private

## Problem (measured)
A live run of the new defaults took 23-104 s per question and offered to send plain questions to Claude Code. The sandboxed benchmark had reported 4.2 s.

Cause: `_local_target` always offers 15 tools. Qwen3-1.7B picks one for ordinary questions, then must read the result at about 40 tok/s, which trips the 20 s read timeout. `converse()` then runs the old local prompt, which evicts the prompt cache.

Probe on the same question: with tools, `knowledge_search` was called and no answer given. Without tools, the first token came at 0.6-1.6 s with a direct answer. The template puts tools after the system text, so dropping them keeps the cached system prefix.

## Speed and reasoning
The local model never thinks. Thinking made it slower and worse: first sentence 4.2 s to 20.6 s, score 0.66 to 0.42 (Phase 0). A 600-token budget also cannot finish inside the 25 s answer deadline at 14 tok/s.
Fast answers come from the local model. Deep questions go to the free cloud models at high reasoning effort first, with the local model as the offline fallback.

## Privacy design
Private data never enters a model prompt unless code asks for it by name.

- `top_facts`, `recent_turns` and `recall` leave private rows out by default. A caller that forgets about privacy cannot leak.
- Requests about private data ("what do you know about me", "forget X", "keep X private", "what do I watch on YouTube") are answered by plain code, with no model involved, and those turns are stored as private.
- The tools that return private data are never offered to a model, and `_agent_stream` refuses them if a model names one anyway.

Rejected: marking every local answer as private. Cloud models would then lose the thread of an ordinary conversation.

Known limit: ordinary, non-private chat can still reach a cloud model as recent history, or when someone runs `jarvis_cli.py --reflect`, which summarises old turns.

## Rules for every unit
- No comments and no docstrings in Python files.
- Edit only the files listed for your unit. Do not run git. Do not run the full test suite, only the files listed for your unit.
- Tests use the `temp_db` fixture and never touch the network, the microphone or a real llama-server.
- Importing `brain` must stay light: import heavy modules inside functions.

## Unit A: gear routing
Files: `brain.py`, `autonomy/engine.py`, `tests/test_tier15_gears.py` (new), and existing assertions in `tests/test_tier9_streaming_router.py`, `tests/test_tier10_research_safety.py`, `tests/test_tier12_workers_architect.py` that describe the old behaviour.

```
_LEAD = r"^(?:(?:hey|ok|okay|so)\s+)?(?:mike[,\s]+)?(?:please\s+)?(?:(?:can|could|would|will) you\s+)?(?:please\s+)?"

_START_CUES = compiled, IGNORECASE: _LEAD + one of
  open|launch|start|close|play|pause|resume|mute|unmute|skip|run|execute|search|find|look up|look at|google|
  add|create|delete|remove|mark|complete|remind|remember to|set|turn (on|off|up|down)|take a (screenshot|photo|picture)|
  summari[sz]e|dispatch|recommend|suggest|check|show me|plan me|
  (plan|build|design|make|create) (me )?(a|an|the|my) ... (app|site|website|store|shop|system|pipeline|tool|bot)
  followed by \b

_ANYWHERE_CUES = compiled, IGNORECASE:
  https?:// | \byoutu\w* | \bset (a |an )?.*\b(timer|alarm)\b | \blatest\b | \bnews\b | \bweather\b | \bforecast\b |
  (is it|will it) (going to )?rain | \bprice of\b | \bhow much (is|are) (a|an|the)\b | \bhow much (does|do) .* cost\b |
  (my|on|the) screen | \bcamera\b | what do you see | who is (this|here|that) | recogni[sz]e me | \bclipboard\b |
  \bgithub\b | \barxiv\b | papers? on | \btranscript\b | my (agenda|tasks|taste|pinterest) | am i working on | \bclaude code\b |
  \b(search|look) (for|up|online)\b

_gear(user_text, typed=False, deep=None) -> "chat" | "tools" | "deep":
  deep is True, or deep is None and _wants_deep(user_text, typed) -> "deep"
  _START_CUES or _ANYWHERE_CUES matches -> "tools"
  otherwise "chat"

_local_target(tools="none"): puts the tools argument in the dict. The deep argument and both LOCAL_THINK_BUDGET
  settings go away: the payload always sends "thinking_budget_tokens": 0.

_stream_targets(gear): a generator that yields lazily, so the local server starts only when it is reached
  clouds: copies of _cloud_targets() after today's cooldown and cap filters
  chat:  local("none"), then clouds with tools "none"
  tools: clouds with tools "subset", then local("core")
  deep:  clouds with tools "subset", then local("none")
  Skip None.

_PRIVATE_TOOLS = {"youtube_interests", "what_you_know", "keep_private", "forget"}
_agent_stream:
  the cloud "subset" list is built from TOOL_FUNCTIONS without _PRIVATE_TOOLS
  a call to a name in _PRIVATE_TOOLS is never run: its result is "That is private. Ask Fas directly."
  clip each tool result before adding it to msgs:
    local LOCAL_TOOL_RESULT_CHARS (1200), cloud CLOUD_TOOL_RESULT_CHARS (6000)

_converse_stream_inner:
  gear = _gear(...); on_event("gear", gear) when on_event is set
  loop over _stream_targets(gear) as today; max_steps uses the deep value when gear is "deep"
  remember which target answered
  no parts: yield _DOWN_LINE and return; do not call converse(); record nothing
  _DOWN_LINE = "I couldn't get an answer together just now, Fas. Give me a second and ask again."

_record_turn(..., rich, local=False):
  rich and local: run _extract_state_update only when _DURABLE_CUES matches the user text, and with local=True
  _DURABLE_CUES: \b(remember that|i (really )?(like|love|hate|prefer)|my favou?rite|i am|i'm|i work|i live|working on)\b
_extract_state_update(session_id, user_text, reply, local=False):
  local: text = think(prompt, local_only=True) or ""; no cloud call at all. Otherwise as today.

think(prompt, deep, use_tools, local_only, max_steps):
  gear "deep" if deep else ("tools" if use_tools else "chat")
  targets: local only -> [_local_target("core" if use_tools else "none")], else _stream_targets(gear)
  per target: use_tools False -> "none"; use_tools True -> "core" for local, "subset" for cloud

autonomy/engine.py: think(prompt, local_only=True) with no tools. Remove the sentence about TOOL_CALL from the
  prompt. The [NOOP] and [SILENT] handling stays.
```

Gear table for the tests.
- chat: "Why would my YOLO model score high on training data but low on validation?", "what's a good way to make a detector run faster", "should I learn Rust or Go", "explain binary search", "is open source worth it", "how close am I to being senior", "how should I start learning Rust", "I find it hard to focus", "how much does batch size matter", "why do LSTMs forget", "what role does luck play", "how do I design a system that scales".
- tools: "open spotify", "hey Mike can you open spotify", "search for cheap lamps", "plan me a lamp store", "build me a website for lamps", "summarize this youtube video", "set a 5 minute timer", "turn off the lights", "pause", "mute it", "delete the task about lamps", "mark the report as done", "take a screenshot", "look at this", "can you recognize me", "what am I working on today", "is it going to rain", "how much is a macbook", "what's the latest news on YOLO".
- deep: "think hard about my architecture".

Other tests: the chat payload has no `tools` key for local or cloud; the tools gear yields clouds before local; the local server is not started when a cloud target answers first; all-fail yields the down line, records nothing and never calls `converse`; tool results are clipped; no private tool is offered to a cloud target and a named one is not run; a locally answered turn makes no cloud call for extraction; `think(use_tools=False)` sends no tools; autonomy passes no tools.

## Unit B: private storage and controls
Files: `memory/store.py`, `memory/retrieval.py`, `memory/__init__.py`, `tools/about_me.py` (new), `tests/test_tier16_about_me.py` (new).

```
memory/store.py
  _PRIVATE_PREDICATES = ("youtube_interests", "personality_sketch")
  init_db, after the schema:
    facts lacks "private": ALTER TABLE facts ADD COLUMN private INTEGER NOT NULL DEFAULT 0,
      then UPDATE facts SET private = 1 for _PRIVATE_PREDICATES
    conversations lacks "private": ALTER TABLE conversations ADD COLUMN private INTEGER NOT NULL DEFAULT 0
    Another process may add the column first: ignore only the "duplicate column" OperationalError.
  upsert_fact(..., private: bool | None = None):
    flag = private is True, or predicate in _PRIVATE_PREDICATES,
           or any existing row with the same subject and predicate is private
    insert with flag; on a match keep MAX(private, flag)
  top_facts(subject, limit, include_private=False)
  recent_turns(session_id, n, include_private=False)
  record_turn(..., private=False), append_turn(..., embedding=None, private=False)
  compact(): private rows are left out of the transcript sent to generate_text. They are still deleted when stale.
    If only private rows are stale, delete them without calling generate_text.
  list_facts(subject="Fas") -> dicts with id, predicate, value, confidence, private
  set_fact_private(ids, private=True) -> count
  delete_facts(ids) -> count
  delete_turns_matching(words) -> count. A row matches when it contains EVERY word as a whole word, ignoring case.
    Delete the conversations row and its conversations_fts row. Compare with CAST(turn_id AS TEXT): backfilled
    ids are integers and the others are text. Also delete FTS rows whose own content matches.
    Also delete events rows whose payload matches, and blank matching last_topic, current_project,
    open_threads and pending_followups entries in active_state.

memory/retrieval.py
  recall(..., include_private=False): leave out FTS rows whose turn is private in conversations

tools/about_me.py
  _PROFILE_KEYS = control key -> words that name it:
    taste_profile, taste_summary: taste, pinterest
    personality_sketch: personality, sketch
    youtube_profile, youtube_profile_raw: youtube
  _topic_words(topic) -> lower-case words, len > 2, minus stopwords (it, that, this, about, the, everything, all, my, ...)
  _match(words) -> facts where every word is a whole word in the predicate (underscores as spaces) or the value
  what_you_know() -> up to 12 facts, private ones marked "(private)", then which profiles exist. Spoken-friendly, no markdown.
  keep_private(topic) -> mark matches private; say how many, or that nothing matched
  forget(topic) -> delete matching facts and turns, clear profile keys named by the topic (and their facts).
    No topic words: delete nothing and ask what to forget. The reply gives counts and never repeats the topic.
  handle_private_request(user_text) -> tuple[str, bool] | None, meaning (reply, record_turn):
    "what do you know about me", "tell me what you know about me", "what have you learned about me"
        -> (what_you_know(), True)
    "what do i watch on youtube", "my youtube interests|history|profile" (questions only)
        -> (tools.youtube_profile.youtube_interests(), True)
    ^[lead words]keep|make (.+) private$ -> (keep_private(topic), True)
    ^[lead words]forget (about |that |everything about )?(.+)$ with at least one topic word
        -> (request_confirmation("forget", {"topic": topic}, "That deletes it from my memory for good, Fas. Go ahead?"), False)
    Anything else -> None, including "forget it", "don't forget to call", "why do LSTMs forget".
```

Tests: migration on an old-schema database keeps rows and marks existing private predicates; private survives reinforcement and is inherited by a new value of the same predicate; private facts, turns and recall hits are absent by default and present with `include_private=True`; compact never passes private text to `generate_text` (monkeypatch it); forget removes facts, turns and FTS hits, including an integer `turn_id`; "car" does not delete "care"; forget("") and forget("everything") delete nothing; the reply does not contain the topic; the `handle_private_request` table above.

## Unit C: integration (planner)
- `brain.py`: call `handle_private_request` in `_converse_stream_inner` and in `converse()`, right after the pending-confirmation check. Record those turns with `private=True`, or not at all when told so.
- `converse()` and `_groq_converse_loop`: leave `_PRIVATE_TOOLS` out of the tools offered and never run them.
- `tools/__init__.py`: register the new tools so a confirmed `forget` can run.
- `tools/safety_gate.py`: confirmation window 6 s to 30 s. Any other reply still cancels it.
- `tools/pinterest.py`: write the personality sketch with the local model only, with its input capped to fit the context; drop the sketch from `my_taste`; when the taste facts are private, `taste_summary` returns "" and `my_taste` and `recommend` decline.
- `scripts/live_check.py`, README, `security-review` of the cloud payload paths, live check, push, merge.

## Skills
- Units A and B: `caveman:surgical-patch`, `python-testing-patterns`.
- Unit C: `security-review`, then `caveman:verify-and-stop`.

## Done when
- Live chat questions: first spoken sentence under 8 s, no tool calls, on the real server.
- Every test file passes.
- No private fact, turn or profile appears in a cloud payload.

## Outcome (2026-12-28)
All measurements are from the i3-1115G4 laptop.

### What changed from the plan
- The local model is Qwen3.5-2B Q4_0. Qwen3-1.7B ran at the same speed and answered worse. Qwen3.5-4B answered best, but with the offline voice its first sound took 11.8 s and one answer had 16.8 s of pauses.
- Local conversation has its own short prompt and its own module, `local_chat.py`. It sends the model its earlier tokens unchanged and adds the new words at the end.
- Private tools are absent from `TOOL_MAP`, so a model that names one gets "Unknown tool".
- Turns no longer call `compact()`. Offline, it deleted old conversation without saving a summary. It now deletes nothing unless the summary succeeds.
- `net.py` checks the connection first, so an offline turn skips every cloud call.
- Closing Mike by force now stops `llama-server` too, through a Windows job object. Before this, each forced close left about 2 GB in use.
- `--cache-ram` is capped at 256 MB. Its default is 8 GB, more than this laptop has.

### Ideas tested from github.com/dialectmaterial/extensa
| Idea | Result |
|---|---|
| Read only the new words each turn | Follow-up first word fell from 2.3-2.7 s to 0.4-0.8 s. Adopted. |
| Pin one thread per physical core | 7 to 10% faster writing. Adopted. |
| Predict repeated text (`ngram-mod`) | No gain in conversation. |
| Built-in draft layers (`draft-mtp`) | The model file has none. |

### Offline voice
- Kokoro in full precision makes speech in 0.54 to 0.67 of its playing time. The int8 file took about 8 times its playing time, because this CPU is slow at `ConvInteger`.
- The integrated GPU through OpenVINO reached 0.82 to 0.92 at best and recompiled for every new sentence length.
- The voice needs phonemes from `misaki`. Raw `espeak` phonemes changed the vowels and it stopped sounding like Mike.

### Longer offline answers (2026-12-29)
- The four-sentence cap is gone. The prompt asks for a paragraph of four to seven sentences on real questions, which gave 100 to 146 words.
- Without the cap the model sometimes looped on one sentence. An answer now ends when a sentence repeats, or when three in a row open with the same two words.
- Offline thinking was tried again at 100, 250 and 300 tokens. It added 11 to 55 s and the answers were no better, so it was removed.
- Long answers invent a past, such as clients and launches. Prompt rules, a lower temperature and a sentence filter did not stop it. The diary therefore reads only what Fas said.
- 4 threads against 2 pinned threads, on a busy laptop: 8 to 12 against 4.5 to 13 tokens per second, with no clear difference in speech pauses. The setting stays at 2.

### Still open
- Offline, the first spoken words of an answer take 7 to 8 s, and a tool request takes about 18 s.
- The 2B model gets some technical details wrong.
- `data/memory.db` still holds old test conversations.
