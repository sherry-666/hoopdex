---
name: nba-shorts
description: Topics, scripts and production of the Hoopedia YouTube Shorts about NBA games and the 20 AI picks. Use when asked for a Short, a video outline, a daily topic (选题), a post-game recap of the AI picks (赛后总结, 爆冷), a Short's cover, title, description or tags.
---

# Hoopedia Shorts

English YouTube Shorts (1080×1920) about NBA games, told through what the 20 AIs on hoopedia.xyz picked. The owner writes Chinese: reply in short, plain Chinese. The video, title, description and tags are in English.

## What the owner wants

**Topic**
- One theme per video, opened with a question in the first seconds that makes people watch to the end. Name the game.
- Good topics: the biggest game of the day; AIs that switched picks, and why; something counter-intuitive; all AIs wrong; all AIs right for the right reason.
- Not a round-up that goes through several games or topics.

**Analysis**
- Explain the result with what happened on the court: tactics, coverage changes, who guarded whom, whose threes nobody could stop, surprise performances, a player back from injury. Not "the data was wrong".
- Tie every point to the predictions: "17 AIs named Reaves, none mentioned turnovers".
- Give the AIs' own reasons, and those of Hoopedia's model where useful. Leave out reasons that are factually wrong.
- Credit role players for what they did (Caruso on LaMelo), not only the stars.
- Go easy on pick-and-roll talk and diagrams.
- No jargon such as "net rating". Say it in plain words.

**Storytelling**
- Flow like a story. No "one, two, three, four". Move with "Start with the Lakers", "But the real story", "Now, the Wolves", "Meanwhile".
- End with the next game and "Comment your winner!".

**Pictures**
- Real photos of players or the comic drawings, never a letter in a circle in place of a face.
- Comic drawings are about players, not robots.
- Cover: few big words, one player drawing, our logo worked into the picture, no pens or tray at the bottom. A handwritten "1" reads as "I": write "39 wrong", not "1 was right".

## Workflow

1. **Scan**: `python3 .claude/skills/nba-shorts/scripts/scan.py today` or `results` (US Eastern game date).
2. **Pick the question**, then research it (below).
3. **Send an outline first** in Chinese and wait for a yes. No voice or video before that.
4. **Write the script** (60 to 80 seconds, about 170 to 200 words) and check every number.
5. **Make it** with the toolkit, look at test frames, render, check, and send the video with its cover.
6. **Send title, description and tags**, plus what is not certain and which links to check.

## Facts

- AI picks: `/api/ai-arena/game/{id}` (`rounds.early`, `rounds.final`, each pick with `reason`). Count names with a search over all 20 reasons. "None mentioned X" must be true for every reason of the round you quote, so search synonyms too.
- Results and scorers: `/api/record`, `/api/review/{id}`. Player lines: `/api/player/{id}/recent?limit=40`. Rosters and schedule: `/api/team/{TEAM}/{season}`. Model and injuries: `/api/predict/game/{id}`. All under `https://www.hoopedia.xyz`.
- The early round is about 24 hours before tip-off, the final one within the last 60 minutes. So "who switched" is known only shortly before a game, not at noon for an evening game.
- Final scores only from a source that says the game is over. A live score is not a result.
- Tactics are not in our data. Find them in recaps with web search, on local beat sites. Usually only search summaries can be read: say so, link the page, and ask the owner to check key claims before publishing.
- Keep apart what a source reports, what our data shows and what is our own reading. No "the coach decided to" without a source. Look for other explanations (a hot hand, an injury, a missing teammate).
- Compare with a player's average before calling a number unusual.
- Quarter splits, fast-break points and play-by-play are not in our data either: name the source in the small line on screen.
- Diagrams carry "Diagram, not tracking data". Never show simulated numbers as real.

## Rules

- No betting lines or odds.
- Photos: CC BY, CC0 or public domain with the credit on screen and in the description, or a picture the owner supplies. Say when a supplied picture's licence is unknown. Only crop and resize real photos: no cut-outs, recolouring, or changes to the person, their clothes or the scene, nothing degrading. Do not commit photos of unknown licence: this repository is public.
- Drawings: comic style with plain jerseys, never photoreal.
- "AI-made" stays visible for drawings and voice; answer "Yes" to YouTube's altered-content question.
- No keys in the repository or in chat.

## Voice (ElevenLabs)

- Voice "Olumide Gbenro" (`0m1WGWVzxS7KbWobXtnw`), model `eleven_v4`, one take. Confirm the id with `creative_list_voices` if a call refuses it.
- Write "A-I's" in the prompt: "AIs" is spoken as one syllable. Captions show "AIs".
- Capitals add stress (FOURTEEN). Write numbers as words.
- Check the facts before generating, and never repeat a call to retry: each one costs credits. Report the credits used.
- Longer takes that cover a whole game sound more natural than one take per point.

## Toolkit

`toolkit/` holds the whiteboard Short "Why did the AI picks flop on Christmas?" as a worked example. Copy it to a scratch folder and change it there. Voice takes, photos and the drawing are not in the repository, so the example does not render until they are replaced.

| File | Job |
|---|---|
| `build.py` | checks every fact against the site, lines up the voice takes, sets the cue times and captions |
| `scenes.js` | the scenes, drawn from the cue times `M.*` |
| `mk_page.py` | header, small credit lines and photos of the episode; writes `page.html` from `base.html` |
| `audio.py` | voice, beat and marker sounds (`python3 audio.py M`) |
| `thumb.mjs` | the cover |
| `frames.sh` | test frames and cover on one sheet, `sheet.jpg`; takes seconds |
| `publish.sh NAME` | renders every frame, puts the cover into the last half second, checks length and loudness; about a minute |
| `getv.py ID=name` | saves finished ElevenLabs takes of this session: `v_name.mp3` and the word times `v_name.json` |

Order: `getv.py`, `build.py`, `frames.sh`, look at `sheet.jpg`, `audio.py M`, `publish.sh NAME`. Set `REPO` if the repository is not at `/home/user/hoopdex`.

Before sending, check:
- every scene at its fullest moment: nothing cut off, nothing overlapping, small line inside the board
- no silence or black frames, about -14.5 LUFS, the last frame is the cover
- the numbers on screen equal the spoken ones

## Text for YouTube

- **Title**: the question, one hard number, one or two emoji, `#shorts`. Under 100 characters.
- **Description**: two or three sentences on what the video shows; "Next up: ... Comment your winner! 👇"; "Visit https://www.hoopedia.xyz for every AI pick, win chances and more stats."; "AI picks were locked before each game. Voice and drawings are AI-made."; photo credits.
- **Tags**: comma separated: NBA, both teams, the matchup, the players named, AI predictions, Hoopedia.
- Title, cover and video use the same number.

## Daily topic report (noon)

Run the scan for today, then give in Chinese:
1. **今天最推荐**: the question in English and Chinese, the game and tip-off time (Eastern), why people would watch, two or three facts from the scan, the angle.
2. Two more options, in one or two lines each. Use different kinds: big game, a switch, counter-intuitive.
3. What is not certain yet, such as a star's status, and when the final picks come in.

Check injury news and storylines with web search and link what you use. If the day has nothing good, say so. A single AI against 19 is not a topic by itself: some models do that often.

## Post-game report (after the last game)

Run the scan for results, then give in Chinese:
1. **一句话结论**: how many picks were right, and whether there was a surprise.
2. **意外**: games all or most AIs got wrong, and what happened on the court (search recaps, link them), tied to what the AIs said.
3. **说得准**: an AI, or all of them, right for a reason that the box score confirms. Quote the reason and the number that proves it.
4. Switches just before tip-off that paid off or backfired.
5. **最值得做的视频**: one question, with a three-line outline. If it was a normal night, say that no video is needed.

If a game is not final yet, name it and leave it out of the totals.
