---
name: nba-shorts
description: Topics, scripts and production of the Hoopedia YouTube Shorts about NBA games and the 20 AI picks. Use when asked for a Short, a video outline, a daily topic (选题), a post-game recap of the AI picks (赛后总结, 爆冷), a Short's cover, title, description or tags.
---

# Hoopedia Shorts

English YouTube Shorts (1080×1920) about NBA games, told through what the 20 AIs on hoopedia.xyz picked. The owner writes Chinese: reply in short, plain Chinese. The video, title, description and tags are in English.

## What the owner wants

**Topic**
- One theme per video, opened with a question in the first seconds that makes people watch to the end. Name the game.
- The conflict comes in the very first second, in words anyone understands ("Curry is playing HURT!"). Never open with the AIs or a number.
- Best bet: news about a star before a game (out, hurt, back). A recap needs background and holds viewers less, so give it a surprise and end on the next game.
- Good topics: the biggest game of the day; AIs that switched picks, and why; something counter-intuitive; all AIs wrong; all AIs right for the right reason.
- Not a round-up that goes through several games or topics.

**Analysis**
- Every conclusion rests on data: see "Derive it or test it" below.
- Explain the result with what happened on the court: tactics, coverage changes, who guarded whom, whose threes nobody could stop, surprise performances, a player back from injury. Not "the data was wrong".
- Tie every point to the predictions: "17 AIs named Reaves, none mentioned turnovers".
- Give the AIs' own reasons, and those of Hoopedia's model where useful. Leave out reasons that are factually wrong.
- Credit role players for what they did (Caruso on LaMelo), not only the stars.
- Go easy on pick-and-roll talk and diagrams. Look for the matchup nobody expects and what it opens up for a teammate.
- No jargon such as "net rating". Say it in plain words.

**Storytelling**
- Flow like a story. No "one, two, three, four". Move with "Start with the Lakers", "But the real story", "Now, the Wolves", "Meanwhile".
- End with the next game and "Comment your winner!".

**Pictures**
- Show it, do not list it: play the action as an animation (a cut, a block, a shot through the net, a tug of war) instead of a screen full of numbers. At most one or two numbers per scene.
- Real photos of players or the comic drawings, never a circle with a letter or a word in it, for a player, a team or an opponent.
- No pens, tray, source strip or "AI-made" line on screen. Sources and the AI note go into the description.
- Comic drawings are about players, not robots.
- Cover: few big words, one player drawing, our logo worked into the picture, no pens or tray at the bottom. A handwritten "1" reads as "I": write "39 wrong", not "1 was right".

## Workflow

1. **Scan**: `python3 .claude/skills/nba-shorts/scripts/scan.py today` or `results` (US Eastern game date).
2. **Pick the question**, then research it and test every claim with data (below).
3. **Send an outline first** in Chinese and wait for a yes. No voice or video before that. Next to each point, say which number proves it, and mark what is only our reading.
4. **Write the script** (60 to 80 seconds, about 170 to 200 words) and check every number.
5. **Make it** with the toolkit, look at test frames, render, check, and send the video with its cover.
6. **Send title, description and tags**, plus what is not certain and which links to check.

## Derive it or test it

The owner's rule: never pass on a conclusion from a press conference or an article as it stands. Derive it from data, or test it with data first.

1. Turn the quote into something countable. "Our offense got stagnant" becomes: fewer assisted baskets? more shots off the dribble? a lower share of makes, and in which quarter?
2. Count it: `python3 .claude/skills/nba-shorts/scripts/pbp.py GAME_ID` (quarters, long threes, who assisted whom, runs, the score while a starter sat; `--plays 3` lists a quarter).
3. Compare it: `pbp.py GAME_ID --season TEAM` puts tonight next to the team's other games. A number is only a story if it is unusual for that team.
4. Look for the explanation that competes with yours. Assisted baskets also fall when open shots miss; a win can simply be a hot night from three. If that explains more points, say that one first.
5. Sort the result: **proven** (say it), **fits, but not proven** (say "looked like", or leave it out), **contradicted** (drop it, even if a coach said it).

What this data cannot show: who guarded whom, passes that led to a miss, players standing around, isolation calls, what a coach ordered. Without another source, do not claim these. A quote may be used as a quote, with the speaker's name, next to the number that supports it.

Example, Thunder 119-102 Rockets, December 27, 2026. The coach said his players took turns hunting mismatches while the others watched. Counted: after halftime Houston made 12 of 40, only 5 of the 12 assisted, and took the largest share of shots off the dribble of the 26 games compared. That fits. The bigger gap was from three after halftime: Thunder 11 of 16, Rockets 1 of 11. "The others watched" itself cannot be counted.

## Facts

- AI picks: `/api/ai-arena/game/{id}` (`rounds.early`, `rounds.final`, each pick with `reason`). Count names with a search over all 20 reasons. "None mentioned X" must be true for every reason of the round you quote, so search synonyms too.
- Results and scorers: `/api/record`, `/api/review/{id}`. Player lines: `/api/player/{id}/recent?limit=40`. Rosters and schedule: `/api/team/{TEAM}/{season}`. Model and injuries: `/api/predict/game/{id}`. All under `https://www.hoopedia.xyz`.
- The early round is about 24 hours before tip-off, the final one within the last 60 minutes. So "who switched" is known only shortly before a game, not at noon for an evening game.
- Final scores only from a source that says the game is over. A live score is not a result.
- Tactics are not in our data. Find leads in recaps with web search, on local beat sites, then test them as above. Usually only search summaries can be read: say so, link the page, and ask the owner to check key claims before publishing.
- Keep apart what a source reports, what our data shows and what is our own reading. No "the coach decided to" without a source. Look for other explanations (a hot hand, an injury, a missing teammate).
- Compare with a player's average before calling a number unusual.
- Quarter splits and play-by-play come from ESPN's public game summary, read by `pbp.py`; name ESPN in the description. The answer also holds betting odds: never use them. NBA.com's own files refuse this kind of access, so do not work around that.
- The order of events is a fact too. Check the clock in the play-by-play before saying one thing led to another.
- Say what the source says and no more: "hunting mismatches" is not "isolation", and "the team" is not "Durant".
- Diagrams carry "Diagram, not tracking data". Never show simulated numbers as real.

## Rules

- No betting lines or odds.
- Photos: CC BY, CC0 or public domain with the credit in the description, or a picture the owner supplies. Say when a supplied picture's licence is unknown. Only crop and resize real photos: no cut-outs, recolouring, or changes to the person, their clothes or the scene, nothing degrading. Do not commit photos of unknown licence: this repository is public.
- Drawings: comic style with plain jerseys, never photoreal.
- "Voice and drawings are AI-made" goes into the description, not on screen; answer "Yes" to YouTube's altered-content question.
- Nothing is published without the owner's word, on YouTube or on X.
- No keys in the repository or in chat.

## Voice (ElevenLabs)

- Voice "Olumide Gbenro" (`0m1WGWVzxS7KbWobXtnw`), model `eleven_v4`, one take. Confirm the id with `creative_list_voices` if a call refuses it.
- Write "A-I's" in the prompt: "AIs" is spoken as one syllable. Captions show "AIs".
- Capitals add stress (FOURTEEN). Write numbers as words.
- Check the facts before generating, and never repeat a call to retry: each one costs credits. Report the credits used.
- Longer takes that cover a whole game sound more natural than one take per point.
- Cutting a take: use `atrim` and `asetpts` inside the filter. With `-ss` as an output option the fade-out counts from the start of the original and silences the clip.
- Spell hard names by sound in the prompt and correctly in the captions.

## Toolkit

`toolkit/` holds the Short "Curry is playing hurt. So why is Gobert his secret weapon?" as a worked example, with animated plays. Copy it to a scratch folder and change it there. Voice takes and drawings are not in the repository, and `build.py` checks that game's facts as they stood before tip-off, so the example does not render until they are replaced.

| File | Job |
|---|---|
| `build.py` | checks every fact against the site, lines up the voice takes, sets the cue times and captions |
| `scenes.js` | the scenes, drawn from the cue times `M.*`. Reusable: `hoop` (basket with a moving net), `shot` (ball flies through it), `jump`, `bob`, `burst`, `court` and `line` (paths on the floor), `mag` (round player picture), `chip` (AI logo) |
| `mk_page.py` | header and player pictures of the episode; writes `page.html` from `base.html` |
| `audio.py` | voice, beat and marker sounds (`python3 audio.py M`) |
| `thumb.mjs` | the cover |
| `frames.sh` | test frames and cover on one sheet, `sheet.jpg`; takes seconds |
| `publish.sh NAME` | renders every frame, puts the cover into the last half second, checks length and loudness, then runs `voice_check.py`; about a minute |
| `voice_check.py FILE` | looks for every 1.2 seconds of the voice in the finished file; music hides a silent clip from a loudness check |
| `geti.py ID=path` | saves finished ElevenLabs pictures of this session |
| `getv.py ID=name` | saves finished ElevenLabs takes of this session: `v_name.mp3` and the word times `v_name.json` |

Order: `getv.py`, `build.py`, `frames.sh`, look at `sheet.jpg`, `audio.py M`, `publish.sh NAME`. Set `REPO` if the repository is not at `/home/user/hoopdex`.

Before sending, check:
- every scene at its fullest moment: nothing cut off, nothing overlapping, nothing in the bottom strip that YouTube covers
- `voice_check.py` says 0 missing; no black frames, about -14.5 LUFS, the last frame is the cover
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
2. **意外**: games all or most AIs got wrong, and what happened on the court, tied to what the AIs said. Find leads in recaps, test them with `pbp.py`, and give the number that proves each one.
3. **说得准**: an AI, or all of them, right for a reason that the box score confirms. Quote the reason and the number that proves it.
4. Switches just before tip-off that paid off or backfired.
5. **最值得做的视频**: one question, with a three-line outline. If it was a normal night, say that no video is needed.

If a game is not final yet, name it and leave it out of the totals.
