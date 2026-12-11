# civsim

A world simulation in the spirit of Civilization, where every person has a mind of their own. The world is plain,
deterministic code that owns all the state and the rules. Each person's **mind** receives an observation and returns
one action, and the world checks it. A mind can be a rule bot or a language model (a local model through Ollama, or
Gemini) that writes its own plans, talks in its own words, keeps a journal and changes its beliefs. People gather,
craft, build houses in storeys, found villages, trade, teach, make art, raise monuments, study new ideas and pass on
what they know (or lose it) over generations. A 3D viewer shows it all live, and you can walk in as a newcomer and
talk with anyone.

![A town with its statues and carvings, and the mind of one of its people: what they feel and why, and what matters to them](docs/images/town-mind.jpg)

| | |
|---|---|
| ![A town by the sea at noon, with roads, forests and a mountain ridge](docs/images/town-noon.jpg) | ![The same town at night, lit by its fires](docs/images/town-night.jpg) |
| ![A generated land in winter: coast, rivers, mountain ranges and forests](docs/images/winter-above.jpg) | |

*The realms: a 1024×768 hex world generated from a seed, with plates, rivers and climate, eight peoples, towns,
strongholds, caves and magic (`worlds/realms.json`). Rule bots run these pictures.*

## Quick start

Python 3.11 or newer; the runtime needs only the standard library.

```bash
python -m venv .venv && source .venv/bin/activate
python -m pip install pytest                 # the only dev dependency
python -m civsim.sim.runner --turns 300 --seed 1          # rule bots on the default world, in the terminal
python -m civsim.sim.server --data runs/dev --world worlds/realms.json --backend rule --tick 0.3 --auto
#   then open http://127.0.0.1:8765/3d (the realms take about a minute to load)
```

Language-model minds need [Ollama](https://ollama.com) with a model pulled (for example `qwen2.5:7b-instruct`):

```bash
python -m civsim.sim.server --data runs/valley --world worlds/realm-pair.json --backend planner \
    --local-model qwen2.5:7b-instruct --tick 15
```

The rest of this file documents each part as it was built, milestone by milestone.

## Run

```bash
python -m pip install pytest          # only dev dependency
python -m pytest -q                   # ~980 tests, ~9 min; -m "not slow" for the quick ones
python -m civsim.sim.runner --turns 300 --seed 1 --log runs/rule_seed1.jsonl
python -m civsim.sim.runner --backend random --turns 200   # baseline: random bots starve
```

The runner prints a per-person summary (alive/dead, body, inventory, known recipes, action counts, mood, current task, drives) and writes a JSONL log: one header (world spec + initial state), one line per turn (every observation, action, mind state, event and a state hash), one footer.

## Layout

```
civsim/
  world/     world.py (state, turn resolution), tile.py, building.py, resources.py, recipes.py
  body/      person.py (position, inventory, knowledge, energy), items.py (tool effects)
  mind/      mind.py (Mind: drives, mood, map, memory), drives.py, memory.py, experience.py, social.py,
             backends/{random_bot,rule_bot,decisions_bot}.py, llm/{client,prompt,talker,fake}.py
  protocol/  actions.py (catalog + validators), legal.py (per-turn legal options), geometry.py (square/hex), observation.py, trade.py, events.py
  evo/       genome.py (person genes), worldgen.py (world genes → hex world), metrics.py, search.py (control, GA, MAP-Elites)
  sim/       runner.py (turn loop + CLI), compare.py (backend comparison), log.py (JSONL), replay.py (viewer export)
viewer/viewer.html     replay viewer template (self-contained, no dependencies)
worlds/realm.json          the big world: 96×72 hexes, 4 bands of 10, animals, families, fire, build grid, magic
worlds/realm-pair.json     the default: the same map with two people (Lelu and Denel), for watching LLM minds
civsim/world/base.json     the small 9×8 hex world; also the base recipes, items and body the generators start from
tests/worlds/              small fixtures: prototype.json (8×8 square), evo.json (16×12 with families)
tests/
```

## Rules in one screen

- **Worlds** (14 Nov 2026): `worlds/` holds the two worlds we play, `realm.json` and `realm-pair.json` (the default). Every other world is generated on demand with `python -m civsim.world.gen` or `python -m civsim.evo.worldgen` into `runs/`; the commands in this file that read `runs/<name>.json` assume you've made it. The rules below describe the small world, `civsim/world/base.json`.
- **Map**: 9×8 hex grid (`civsim/world/base.json`), or the original 8×8 square grid (`--world tests/worlds/prototype.json`). Grass (berries, buildable), forest (wood, berries), water (fish, not walkable), rock (stone).
- **People**: Ada (knows `stone_axe`), Bram (`fishing_rod`), Cleo (`fire`). Everyone knows `hut`. Carrying capacity 20, energy 0–10.
- **Body**: satiety 0–10 drops 1 every 3 turns; at 0 you lose 1 health per turn; health 0 = death. Health regrows +1 every 5 turns while satiety ≥ 6. Berries restore 2, fish 4. Tunable in the world file's `body` section.
- **Actions**: `move`, `gather`, `eat`, `craft`, `build`, `respond_trade`, `offer_trade`, `talk`, `rest`, `wait`. Resolved in that order each turn; ties go by person id.
- **Validation** happens twice: at submit (against start-of-turn state) and again just before applying (state may have changed). Rejections cost nothing and come back as `action_rejected` events in the person's next observation.
- **Gathering**: contested tiles split one unit at a time. Stone axe doubles wood; fish needs a rod and adjacent water.
- **Trade**: offers reach up to 2 tiles and last 3 turns; checked again on accept.
- **Talk**: range 1; naming a recipe you know teaches it.
- **Regen**: berries every 5 turns, fish 4, wood 8, stone never.
- **Robustness**: a mind that raises or returns garbage becomes `wait`; it can never crash the world.

## Minds

- **Drives** (0 satisfied … 1 desperate): `hunger`, `rest`, `safety` are read from the body; `curiosity`, `social`, `ambition` drift up each turn and are satisfied by events (new tiles, talking, crafting, building, trades).
- **Traits** scale drift and urgency by keyword (`curious`, `social`, `making things`, `hoards food`, `cautious`, …; see `TRAIT_MODIFIERS`). Body drives escalate steeply near 1, so no personality can out-want survival.
- **Mood / arousal** follow unmet needs and recent outcomes (smoothed).
- **Remembered map**: tiles seen, tiles found blocked, where people were last seen, what recipes it has taught to whom.
- **Rule bot**: works down its drives by urgency; each drive has a greedy handler (eat → gather → walk to remembered food; explore the frontier; walk to people and teach them recipes; pick the cheapest unmade recipe and collect for it; answer trade offers).

Measured over 20 seeds × 300 turns: no deaths; time spent per drive differs between people by 0.23 on average (total variation distance). Ada explores and builds and never talks; Cleo spends about a quarter of her turns seeking company; Bram eats early and idles most.

## LLM minds (milestone 3)

The `decisions` backend uses the [Gemini Decisions API](https://aistudio.google.com/docs/decisions-api) (`gemini-decision-1`), which scores a closed set of options instead of generating text.

Each turn, for each person:
1. The world lists every **legal option** (`protocol/legal.py`), each already validated, with a plain-English description ("Walk east to forest; 6 wood", "Show Bram how to make a stone_axe").
2. The mind adds **intent options** from its memory ("Head toward the food you know of", "Go to Cleo", "Explore") that resolve to this turn's step through rule-bot pathfinding.
3. One request goes out: the person's situation as a short text (~650 tokens: personality, body, feelings, surroundings, remembered places, last turn) plus two questions: `action` (choice over the options) and `feeling` (a 0–4 score blended into mood).
4. The returned probabilities are **sampled** with a temperature and a penalty on recently repeated choices, so characters don't loop.
5. `talk` lines come from templates, or from a Gemini text model if you pass `--talk-model`.

Because it only picks from legal options, it never submits an invalid action. Any API error, quota hit or malformed response falls back to the rule bot for that turn.

```bash
export GEMINI_API_KEY=...            # from Google AI Studio
python -m civsim.sim.runner --backend decisions --turns 50 --free-tier --log runs/llm.jsonl
python -m civsim.sim.runner --backend ada=decisions,bram=rule,cleo=rule --turns 100 --free-tier
python -m civsim.sim.compare --backends rule,decisions --seeds 3 --turns 100 --free-tier
python -m civsim.sim.runner --backend decisions --fake   # offline fake client, no key
```

`--free-tier` paces requests under 45K tokens and 180 requests per minute, which is about 20 turns a minute for 3 people. Cost is about $0.0002 per person-turn ($0.10 per 1M input tokens, output free), so roughly $0.20 for 3 people over 200 turns. Each turn of the log records every mind's top 5 options and their probabilities under `minds.<id>.debug`.

The fake client checks requests against the documented limits and uses a crude keyword heuristic to choose. It's for tests and offline demos only and says nothing about how Gemini would choose.

## Local LLM minds

The `local` backend runs minds on a model served from your own machine: no API key, no cost, nothing leaves the computer.

```bash
ollama pull gemma4                    # or any chat model you like
python -m civsim.sim.runner --backend local --local-model gemma4 --turns 30 --log runs/local.jsonl
python -m civsim.sim.runner --backend ada=local,bram=rule,cleo=rule --turns 100      # mix per person
python -m civsim.sim.replay runs/local.jsonl --html runs/local.html

# LM Studio, llama.cpp server or any OpenAI-compatible server:
python -m civsim.sim.runner --backend local --local-api openai --local-url http://localhost:1234/v1 --local-model <name>
```

You can set `CIVSIM_LOCAL_MODEL` and `CIVSIM_LOCAL_URL` in `.env` instead of passing flags.

How it works (`mind/llm/local.py`): each turn the person's situation and the numbered legal options go to the model, which answers in JSON (enforced with a schema where the server supports it) with its top three options in order, how the person feels (0–4), and how memorable each new event is. The ranked picks become weights of 0.6 / 0.25 / 0.15 and go through the same sampling, repeat penalty, mood and memory code as the Gemini backend. Talk lines are written by the same model (`--no-local-talk` for templates). An unusable reply falls back to the rule bot for that turn, and the summary reports how many did.

Speed depends on your machine and model: one request per person per turn of roughly 700 prompt tokens and 30 output tokens. Small models (2–4B parameters) are the practical choice for long runs; start with 3 people and a few dozen turns.

## Planning minds (generative)

The `planner` backend lets a local model act outside a menu. Instead of picking one pre-listed option per turn, the model writes a plan of up to five steps from a small verb vocabulary with free parameters, and the planner carries it out over as many turns as it takes.

```bash
python -m civsim.sim.runner --backend planner --local-model qwen2.5:7b-instruct --turns 60 --log runs/plan.jsonl
python -m civsim.sim.runner --backend planner --fake --turns 100        # offline fake model, no server
```

- **Verbs** (`mind/llm/plan_prompt.py`): `go_to` (a resource, person, building, terrain or `x,y`), `explore` (optionally looking for something), `gather` (an amount), `eat`, `rest` (until an energy level), `craft`, `build`, `talk` (its own words, optionally teaching a recipe or telling where a resource is), `offer_trade` (any bundle: `"2 wood, 1 fish"`), `respond_trade`, `start_family`, `wait`. The legal options are still shown, but only as hints.
- **The planner** (`mind/backends/planner_bot.py`) turns the current step into one action per turn:
  - It finds paths over the remembered map, and talk and trade steps walk over to the person first.
  - `craft`/`build` fetch missing materials, exploring first if needed. `build` looks for open ground.
  - It rests first instead of attempting an action it lacks the energy for.
  - It accepts sloppy spellings (`berry`, `stone axe`).
- **The model is called again** only when something calls for it: the plan ran out, a step failed or the world rejected an action (the reason is in the next prompt), someone spoke or made an offer, hunger got serious with no food in the plan, the person is exhausted, or the plan is 20 turns old.
- **Reflexes** need no model: rest at 0 energy, and eat at fullness 1 or less when carrying food. Any model failure falls back to the rule bot for that turn.
- The world still validates every action; the planner never touches world state.
- The summary shows each person's current plan and why they last replanned. `minds.<id>.debug` in the log has the plan, thought, steps and current step each turn.

### Inner life (milestone 8)

- **Journal**: after each night's sleep, every planner mind writes a private journal entry. The model gets the day's memories, older memories, relationships and current aim, and returns:
  - the entry (3–5 sentences, first person);
  - up to 8 **beliefs** about its world, the people in it and itself (kept, revised or dropped each night);
  - an **intention** for the day;
  - a verdict on any promises others made to this person.

  The intention starts the morning's plan; beliefs and intention appear in every plan prompt. The viewer shows the latest entry, the beliefs and the intention on each person's card. In live worlds, journals are written in the background like plans.
- **Gifts, requests and promises**:
  - A new `give` action hands items to someone next to you, asking nothing back.
  - `talk` can carry a `request` (items asked for) and a `promise` (free text). The listener remembers both, and the plan prompt lists open promises and requests.
  - Gifts raise trust (+0.15). A promise the listener's journal judges kept raises it (+0.12); a broken one lowers it (−0.15).
- **Planner fixes from the first real runs**:
  - Crafting a tool you already own is skipped unless a later step gives or trades it away.
  - Saying "let me show you how to make a stone axe" teaches it.
  - People rest to energy 8 before an action would leave them exhausted, instead of collapsing and replanning.

`--fake` uses `FakePlanClient`, a crude keyword heuristic for tests and offline demos. It says nothing about how a real model plans.

### Two models (S4 of `docs/llm-scale-plan.md`)

```bash
python -m civsim.sim.runner --backend planner --local-model qwen2.5:7b-instruct --small-model qwen2.5:3b-instruct --turns 60
```

- **`--small-model`** (or `$CIVSIM_SMALL_MODEL`) gives the planner a second, smaller model for routine replans: the
  plan finished, a step failed or was rejected, hunger, exhaustion, a new morning, a plan grown old.
- **The `--local-model` keeps the moments that matter:**
  - a person's first plan;
  - replies after being spoken to (they're in the person's own words);
  - gifts, attacks, trades, family and inventions;
  - every nightly reflection and life-story chapter.
- **Summary:** it shows how many calls went to the small model.
- **Checkpoints** remember both models. Resuming without `--small-model` sends everything to the main model.
- **Ollama:** run it with `OLLAMA_MAX_LOADED_MODELS=2`, so both models stay loaded.

### Conversations (C1)

People talk in real conversations, a line at a time, **each speaking from their own mind**:
- **Where the conversation lives:** each person keeps their own thread of what they said and heard
  (`mind/conversation.py`). There is no shared script.
- **Who writes a line:** the speaker's own model call. It sees their personality, feelings, values, beliefs, creed
  and projects, how they feel about the other person, the gist of their past conversations with them (so they move
  on rather than repeat), and the thread so far.
- **Which model:** protagonists speak through the main model. Townsfolk use the small one, so the whole village
  talks in its own words.
- **What a line can carry** (the world validates every one):
  - a **tone**: friendly, joking, teasing, arguing, comforting, teaching, serious, apologizing or sad;
  - a recipe **taught**;
  - a place **shared**;
  - a **request** or a **promise**;
  - a **belief** put to the other;
  - **end** when it closes the conversation.
- **How long it runs:** a conversation also ends after 10 lines, or after 3 quiet turns. The speaker writes a
  one-sentence gist, which both remember.
- **What follows:**
  - **Tone:** jokes bring joy and a little trust, comfort and apologies warm, arguments bring anger and cost trust.
  - **Beliefs:** a belief someone put to you waits for your nightly reflection. It shows "Ada told you: …", and you
    can take it up (its origin becomes "told by Ada") or argue with it in your journal. The reflection also sees the
    day's conversations.
  - **Planning:** a protagonist rethinks the day once a conversation is over. Before, every line heard triggered
    a whole new plan, which made talk the most expensive thing they did, and they echoed each other's lines (one
    line was said 22 times in 120 turns).
  - **Townsfolk** whose rule bot wants company go over and open a conversation in their own words, at most once
    every 40 turns with the same person.
- **In the 3D view:** speech bubbles appear over whoever is talking, edged by tone. The feed reads like speech:
  *Lelu joked to Denel: "…"*.
- **Unchanged:** rule-bot worlds behave exactly as before.

### Protagonists and townsfolk (S5)

```bash
python -m civsim.sim.server --data runs/realm40 --world worlds/realm.json --backend planner \
    --local-model qwen2.5:7b-instruct --small-model qwen2.5:3b-instruct --protagonists 8 --workers 4 --tick 15
```

- **`--protagonists K`** gives every planner person an inner life, but only K of them a voice by day:
  - **Townsfolk:** they write their nightly reflection (journal, beliefs, values, creed, aspiration, projects) with the
    small model when there is one. By day they live by a **goal-directed rule bot** (`mind/backends/goal_bot.py`):
    - what they make next is a recipe their aspiration or projects name, when one is makeable;
    - their values reorder their drives (learning lifts curiosity, family lifts company, comfort lifts rest);
    - generous people hand over what someone next to them asked for;
    - people who value survival step away from wolves a tile sooner.
  - **Protagonists:** they plan in their own words with the main model, as before.
- **The director** (`civsim/sim/attention.py`) picks the protagonists every 5 turns by salience:
  - **raised by:** being followed in the 3D viewer or played; what just happened to them (talk, gifts, trades,
    attacks, sickness, births, deaths, inventions, building); strong feelings; being new;
  - **lowered by:** quiet days, since the score from events halves every 5 turns.
- **The cast stays steady:** a protagonist keeps the voice for at least 20 turns.
- **Promotion is seamless:** everything they wrote as townsfolk stays theirs, and they start with an urgent first
  plan to get their bearings.
- **What you can see:**
  - the mind state's `tier` says which they are, and townsfolk actions read "by day: …";
  - `/status` lists the current protagonists;
  - checkpoints keep the cast.
- **Off by default:** without `--protagonists`, everyone plans as before.

## Memory, interests and boredom (milestone 4)

- **Encoding** (`mind/experience.py`): events become first-person memories ("Bram taught me how to make a fishing_rod.", "I built my first hut.") with a salience and a valence. Firsts, being taught, trades and starving are strong; routine like eating or gathering is weak unless it really mattered. Salience is scaled up by arousal and down by novelty: the more similar memories already in the recent store, the weaker a new one starts.
- **Two capped stores** (`mind/memory.py`): `recent` and `kept`. A memory's value is its strength, boosted each time it resurfaces and faded by age. A full store only admits a memory that beats its weakest one. `recent` shrinks when the person is worn out; `kept` grows as their life fills out (one more slot every 3 days, up to 24).
- **Recall**: each turn, the memories that match the situation (people in sight, resources around, current needs) come to mind, resurface (once per day at most) and appear in the LLM prompt.
- **Sleep**: at each nightfall (`day_length` in the world file, default 10 turns), recent memories merge by kind ("I ate some berries, and 44 more times like it"), the strongest are promoted into `kept` or refresh an existing kept memory, and kept memories that weren't recalled fade a little.
- **Interests**: per-activity affinities (trading, talking, crafting, building, exploring, fishing, foraging) drift with outcomes. Rare accomplishments move them more than everyday ones. They feed back into drive multipliers, so someone whose trades keep succeeding becomes more of a trader, and repeated rejections sour it.
- **Boredom**: repeating the same action with nothing good coming of it raises boredom, which pushes curiosity up, lowers mood and makes repeats less memorable.
- **With the Decisions backend**, each new memory also gets a 0–4 importance rating as an extra question in the same request. The rating is blended 50/50 with the rule-based salience.

After 300 turns, each person's strongest memories are their own firsts and relationships. For example, Ada: "I made my first stone_axe.", "I built my first fire.", "Cleo taught me how to make a fire."; Bram: "I built my first hut.", "I showed Cleo how to make a fishing_rod."

## Trading and talk (milestone 5)

- **You can see what people carry**: anyone in sight shows their visible goods, so offers go to someone who actually has the thing.
- **Valuation** (`mind/social.py`): one unit of something is worth a lot if I need it for my current goal (or it's food and I'm hungry, or it's my only tool), and little beyond that. Goals are sticky (kept until made), so values don't flip as inventories change.
- **Offers**: the rule bot offers its cheapest spare goods, more of them when it really needs the thing, to the most trusted nearby person carrying it. People who "enjoy bargaining" also trade when they're just being social.
- **Replies**: accept if what I get is worth at least 1.2× what I give, down to 1.0× for someone I fully trust. Never trade an item back the other way within 30 turns.
- **Trust** per person moves with treatment: completed trades, being taught or told where things are raise it; declined or ignored offers lower it. It shapes who you trade with and how generous you are, and appears in the LLM prompt ("someone you trust").
- **Talk shares locations**: `talk` can carry `share: {resource, pos}`. The listener adds it to their map as hearsay, remembers who told them, and trusts them a little more. Heard fish spots are marked as water.
- **LLM side**: `tell_<person>_<resource>` options, trade options only for goods the other person carries, and the prompt shows what people carry, how much you trust them, and what you're working toward.

**Ping-pong found and fixed**: the first version made 15 trades per run, but 75% of them bounced the same goods straight back (Cleo's stone for Bram's wood, then Bram's stone for Cleo's wood). The fixes were sticky goals, never accepting below an even trade, and no reversing a trade within 30 turns. Real trades are rarer (about 2 per 300-turn run, 0% bounced), because once teaching spreads recipes everyone needs the same wood and stone. Milestone 6's buildings should create more varied needs. Location tips spread steadily: 12 in a typical run.

## Buildings and discovery (milestone 6)

Recipes now carry a `description`, optional `effects` and an optional `discover` rule, all in the world file.

| Recipe | Kind | How you get it | Effect |
|---|---|---|---|
| stone_axe | item | Ada starts with it | doubles wood gathered |
| fishing_rod | item | Bram starts with it | catch fish from the water's edge |
| basket | item | discovered after gathering berries 10 times | doubles berries gathered |
| fire | building | Cleo starts with it | food eaten within 1 tile is cooked: +1 berries, +2 fish |
| hut | building | everyone starts with it | resting within 1 tile recovers +3 extra energy |
| farm | building | knows hut, gathered berries 15 times, built something | its tile becomes a berry patch (6 max, regrows every 2 turns) |
| storehouse | building | knows hut, gathered 40 times, built something | owner carries 10 more |
| market | building | completed 2 trades | offers made within 1 tile of it reach 6 tiles |

- **Discovery** is personal and driven by experience. The world keeps counters per person (`gathered`, `gathered:berries`, `built:hut`, `trade_completed`, …) and checks each recipe's `discover` rule at the end of every turn. Discoveries are strong memories ("I figured out how to make a basket.") and spread by teaching.
- **Effects** are applied by the world: shelter when resting, cooking when eating, farm tiles, owner capacity, trade reach. Legal options describe them ("Cook and eat one fish by the fire (+6 fullness)", "Rest in the shelter of a hut").
- **Rule bot**: walks up to 4 tiles to rest in a hut's shelter and up to 3 to cook by a fire, unless the need is urgent.

Over 8 seeds × 300 turns (rule bots): every new recipe gets discovered (median first discovery: basket turn 78, farm 114, market 132, storehouse 174), and every building gets built. Buildings per run went from 4.1 to 8.4, recipes learned or discovered from 3.6 to 13.4, and trades from 2.0 to 3.8. 40% of meals are cooked. Still 0 deaths.

## Replay viewer (milestone 7)

```bash
python -m civsim.sim.runner --turns 300 --seed 7 --log runs/demo.jsonl
python -m civsim.sim.replay runs/demo.jsonl --html runs/demo.html    # then open it in a browser
```

The page is self-contained (the replay is embedded) and works offline. It shows:
- **The map**, lit by the simulation's time of day: it dims through the evening, and at nightfall a note says everyone sleeps and their memories settle. Terrain, resources, buildings (with a dot in the builder's colour) and each person's trail over the last few turns.
- **A card per person**: what they're doing and why, what they said, body, feelings and mood, what they carry and can make, their goal, interests, who they trust, and the memories on their mind. Click a person (on the map or their card) to also see what they keep long-term. With the Decisions backend, the card lists the top options and their probabilities, with the chosen one in bold.
- **This turn's story** as plain sentences.
- **Controls**: play/pause (space), step (← →), scrub, speed, and opening another replay JSON (`python -m civsim.sim.replay log.jsonl -o replay.json`).

Logs now include a compact world state per turn (people, buildings, and only the tiles that changed), which is what the replay is built from. A 300-turn replay is about 0.9 MB.

**Decisions sampling fix found with the viewer**: starving Ada walked away at 5% probability while "eat berries" sat at 34%. The repeat penalty was punishing her for having eaten recently, and the sampler could reach the long tail. Eating and resting are now exempt from the repeat penalty (they're needs, not loops), and sampling only draws from the options that make up the top 90% of probability (`top_p`).

## Hex grid

A world file chooses its geometry with `"grid": "hex"` or `"grid": "square"` (the default when the field is missing). Everything goes through `protocol/geometry.py`, which the world and the minds both use:

- **Hex**: pointy-top hexes in odd-r offset layout, so positions stay `[col, row]` and maps stay readable text (odd rows sit half a hex to the right). Six directions: `e`, `ne`, `nw`, `w`, `sw`, `se`. Vision, talk, trade, building effects and walking all use true hex distance (via cube coordinates). Radius 2 covers 19 hexes.
- **Square**: unchanged. Four directions, Chebyshev distance for ranges, Manhattan distance for walking.
- **Minds** read the grid from each observation (`world.grid`, `world.directions`). The rule bot's pathfinding, exploring and distance checks, the Decisions backend's intent options and the LLM prompt all follow it. On hexes, the prompt describes places like "3 steps north-east".
- **Viewer** draws hexes when the replay's world is hex.

The default world, `hex-valley`, has a forest along the west and south edges, a lake in the middle and rocks in the north-east. Rule bots (8 seeds × 300 turns): 0 deaths, 9.6 buildings, 14.2 recipes learned or discovered and 3.4 trades per run, about the same as on the square map.

## Evolution

Evolution runs on two timescales. Inside a run, people are born, inherit genes, age and die in a world whose resources grow and collapse. Across runs, a search evolves founder genomes and whole worlds.

```bash
python -m civsim.evo.worldgen -o runs/evo.json --seed 2          # generate a 16×12 world with 12 founders
python -m civsim.sim.runner --world runs/evo.json --turns 3000 --log runs/evo.jsonl --light-log 5
python -m civsim.sim.replay runs/evo.jsonl --html runs/evo.html --every 2
python -m civsim.evo.search control    --seeds 8 --turns 2500      # is anything being selected?
python -m civsim.evo.search map-elites --iterations 4 --batch 10 --out runs/archive.json
python -m civsim.evo.search ga         --generations 6 --pop 10
```

### Genes (`evo/genome.py`)
| Gene | Range | Effect | Cost |
|---|---|---|---|
| curiosity, social, ambition, hunger, rest, safety | 0.4–2.5 | how fast each drive builds and how urgent it gets | time on one drive isn't spent on others |
| kin | 0.4–2.5 | how fast the wish for a family builds | each child costs both parents food and a cooldown |
| metabolism | 0.6–1.6 | pace of life: hunger and rest recovery ×m, adulthood and lifespan ÷m | built in |
| vision | 1–3 hexes | how far they see | ±15% hunger per hex from 2 |
| hue | 0–1 | lineage colour only | none: a neutral reference for drift |

Hand-written people get a genome from their trait words, so Ada, Bram and Cleo behave exactly as before. Children's trait words come from their genes. The world enforces body genes; the mind takes its drive multipliers from the genome in each observation.

### Living world (`world/ecology.py`)
With an `ecology` section in the world file, berries, fish and wood grow logistically per tile and a stripped tile stays barren until neighbours reseed it. `seasons` scale growth (winter slows it). Farms keep steady regrowth.

### Life cycle (`world/lifecycle.py`)
With a `life` section, people age, come of age, and die of old age past their lifespan. `start_family(with)` is a proposal the first time and consent when the other adult answers with the same action within 10 turns. Both must be adults, adjacent, fed, off cooldown, not close kin, with a hut within 2 hexes of either. The child gets a mix of both genomes with mutation, starts knowing nothing (unless `inherit_knowledge`), and carries less until adult. Rule bots only ask or agree with people they trust.

### World generator and search (`evo/worldgen.py`, `evo/search.py`)
A world genome (terrain mix and clumping, berry capacity, growth and spread rates, season strength, lifespan, mutation size) generates a playable hex world. `search.py` has three tools:
- **control**: the same worlds with genetic inheritance and with a neutral mode, where children get genes from two random living people. Genes that shift only in the genetic runs are under selection through who has children.
- **ga**: a genetic algorithm over the founders' shared genome.
- **map-elites**: a grid of worlds by mean population and recipes known per person, keeping the longest-lasting, most-generations world per cell, with an archive page.

### What the first runs show
- **Speed**: 20 people × 3,000 turns takes about 10 s (was about 30 s). A society of 40–50 takes about 20 s per 3,000 turns.
- **Carrying capacity**: outcomes vary a lot with the founders' luck. Over 10 seeds × 1,500 turns, 2 founder groups died out and the rest ranged from 3 to about 80 people and still growing. With the safety cap lifted, a thriving society swings between about 70 and 100, held there by starvation. The default cap is 200 so that food, not the cap, sets the limit.
- **Selection** (control, 8 seeds × 2,500 turns): in the 7 genetic runs that produced 20+ births, the `kin` gene rose by 22% of its range (±8%) while the neutral `hue` gene moved under 1%. Curiosity and ambition each fell about 15%. Neutral populations mostly failed to grow (mean population 10 against 31; only 1 of 8 runs had 20+ births), which itself shows that inheriting the wish for a family is what sustains a society, but it leaves the gene-by-gene comparison with almost no neutral sample. A fair comparison needs a neutral mode that keeps populations alive.
- **World search** (MAP-Elites, 40 worlds × 2 seeds × 1,200 turns): 10 cells filled. The best worlds reach 6 generations at mean populations from 8 to 41; richer berry tiles and faster growth support the larger societies.
- **Knowledge erodes**: recipes known per person falls from about 6 among founders to about 3–4 after ten generations. Children start with nothing and teaching doesn't keep up.

### Not built yet
POET-style co-evolution of worlds and founders, an LLM judge of how interesting a run was, food spoilage and rare disasters. Temperament and memory genes were left out on purpose: nothing the rule bot does would select for them.

## A richer world (milestone 9)

```bash
python -m civsim.world.gen -o runs/frontier.json --seed 7 --show       # 32x24 hexes, 10 founders
python -m civsim.sim.server --data runs/frontier --world runs/frontier.json --tick 0.5
```

- **Map** (`civsim/world/gen.py`):
  - Elevation and moisture come from layered value noise, shaped into a continent with a few islands offshore.
  - Biomes are set by percentile, so every map has a similar mix: ocean, beach, grass, scrub, forest, old forest, marsh, hills, copper hills and impassable peaks.
  - Rivers run downhill from the hills to the sea, with a ford every few tiles.
  - Tiles carry an elevation from 0 to 9 (an optional `elevation` map in the world file), which the 3D viewer will use.
- **Materials** have properties: flint is sharp and hard, reeds are fibrous and buoyant, wood is fuel, sturdy and buoyant, plus clay, fiber and copper ore. New recipes are a flint knife and rope.
- **Plants and seasons**: an ecology entry can list `seasons` to grow only then. Berries and herbs grow in spring and summer; mushrooms and pale caps in autumn; roots all year.
- **Not all food is safe**: eating can carry `effects`. Pale caps (a poisonous lookalike of mushrooms) cost 2 health and can kill; herbs heal 1. Anyone within 2 tiles sees someone fall sick. Minds remember foods that sickened them or others and won't eat them again; planner minds are told which foods are dangerous.
- **A founding band**:
  - Founders start as a group that trusts each other (an optional `acquaintances` list per person).
  - The camp has a hut and a fire (optional `buildings` in the world file).
  - Families, ageing and inheritance are on, and lifespan is 900.

  With rule minds, every 32×24 map tested (5 seeds) still had 11–59 people alive after 1,500 turns, over several generations. Smaller 28×20 maps sometimes die out.

## Crafting, invention and boats (milestone 10)

- **Recipes by quality**:
  - A recipe can list `needs` by property (`{"sharp": 1, "sturdy": 1, "fibrous": 1}`), and any materials with those qualities will do: a flint knife or flint for "sharp", rope or fiber for "fibrous".
  - Crafted items can have properties too (rope is fibrous and sturdy).
  - Each person's catalog shows the needs plus a concrete suggestion in `cost`, so every kind of mind can use them.
- **Invention** (`invent` action, 2 energy): combine up to 6 things, of up to 4 kinds.
  - If the qualities cover a hidden (`inventable`) recipe, the inventor learns it, makes the first one from those very materials, and may name it. The world remembers who invented what first.
  - A near miss returns a hint ("it seemed to need something buoyant") and uses nothing up.
  - Invented recipes are taught like any other.
  - Rule minds experiment now and then when they have nothing left to make, follow hints, and go and gather a material with the missing quality.
  - Planner minds get an `invent` verb, see what their materials are like, and are told they can't cross water on foot.
- **Inventions on the frontier**:
  - raft (3 buoyant + 1 fibrous): crosses rivers and the sea;
  - spear (sharp + sturdy + fibrous): fishing without a rod;
  - canoe (after the raft): crosses water and doubles fish;
  - copper axe (needs fire): triples wood;
  - granary (clay store).

  Items can carry a `travel` effect (terrains you can cross while carrying it). Pathfinding in every kind of mind follows it.
- **Islands** hold groves with abundant berries, herbs and obsidian (sharp and hard, found nowhere else): something worth sailing for.
- **Apprenticeship**: a child next to a parent sometimes picks up one of the parent's recipes (`life.apprentice_rate`, 0.01 on frontier worlds).
- **`drop`** puts things down. Raw materials stay on the tile for anyone, and you can't drop your last raft while at sea.
- **Building `spacing`**: no two markets within 5 tiles, storehouses within 3, fires within 2.
- **Measured** with rule minds over 3,000 turns on 6 generated maps:
  - Rafts were invented 11–25 times per run (first around turn 90–240) and spears 1–6 times, often independently by different people, then taught on.
  - People made 56–71 moves over water per run.
  - Generated worlds start with 12 founders, settle the camp where food is plentiful, and let families start at fullness 5. Roots give a winter staple and berries last into autumn. With rule minds, 10 of 10 seeds were alive after 2,000 turns, most with 50–190 people over 8–11 generations.
  - Two planner minds (qwen 7B) among rule minds over 60 turns: they taught, asked others for materials, judged who was stingy, and kept journals, but invented nothing in that short run. Journals sometimes embellish details.

## Animals (milestone 11)

Frontier worlds have deer, rabbits, boar and wolves (`civsim/world/animals.py`, an `animals` section in the world file). Animals are rule-driven, not language models, so there can be hundreds.

- **Grazers** feed in their habitat, keep to herds, and run from people and predators.
- **Wolves** get hungry, chase deer and rabbits, and sometimes attack a person standing next to them.
- **Populations**: animals breed when fed and their neighbourhood isn't crowded, and die of hunger or old age. A species that grows rare is slowly replenished by migrants arriving far from people, so local over-hunting empties a region without wiping out the species.
- **`hunt`** (2 energy): strike an animal next to you. A weapon helps (`hunt_bonus`: spear +0.3, bow +0.45, copper axe +0.2), and so do others hunting beside you. A kill gives meat (5 fullness) and hide (flexible, warm). Boar and wolves fight back.
- **Bow**: an inventable item (flexible + sturdy + fibrous), so hide feeds into invention.
- **Minds**:
  - A predator within 2 tiles makes people afraid, and rule minds flee.
  - Armed rule minds hunt; unarmed ones only strike at harmless animals right beside them.
  - Planner minds get a `hunt` verb, see animals in their prompt, are re-asked when attacked, and flee by instinct when a wolf is next to them.
- **Measured** with rule minds over 3,000 turns on two seeds:
  - People grew to 136 and 200, hunting 220–260 animals and losing 1–6 people to wolves.
  - Every species persisted with swings: boar hunted out locally, rabbits recovering, wolves ebbing and returning.
- **Viewer**: animals appear as small marked dots, with wolves ringed in red.

## Magic (milestone 12)

```bash
python -m civsim.world.gen -o runs/fantasy.json --seed 7 --magic
```

Magic is another kind of craft, off unless a world has `"magic": true`.

- **Where it comes from**: essence is gathered at four standing stones and regrows slowly, so it is scarce. Glowcaps grow in old forest in autumn and winter, and moonstone lies in copper hills. All of them are *arcane*.
- **Spells are recipes of kind `spell`.** They're discovered with `invent` from arcane materials, then taught like anything else:
  - mending (arcane + medicinal): heals 2, yours or a neighbour's;
  - quickening (2 arcane + edible): berries spring up around you;
  - beast-calming (arcane + warm, e.g. hide): predators keep their distance for 40 turns;
  - far sight (2 arcane + glassy, e.g. island obsidian or moonstone): reveals the land 7 tiles around.
- **`cast`** (3 energy) uses the spell's materials every time. Effects only use things the world already does: health, tile food, animal behaviour, map knowledge.
- **Minds**:
  - Rule minds pick up a little of any material they've never handled (so essence ends up in experiments).
  - They calm predators that come close, heal when hurt, and grow food when hungry with none in sight.
  - Planner minds get a `cast` verb.
- **Measured** with rule minds over 3,000 turns on two seeds: beast-calming was invented 3–6 times and taught 131–299 times, and mending once. Spells were cast 7–11 times per run, because essence is rare. Quickening and far sight weren't discovered in these runs.

## The 3D world (milestone 14)

```bash
python -m civsim.sim.server --data runs/fantasy --world runs/fantasy.json --tick 1     # then open http://127.0.0.1:8765/3d
python -m civsim.sim.replay runs/fantasy7.jsonl --every 2 --html3d runs/fantasy7_3d.html  # a self-contained 3D replay
```

`viewer/world3d.html` is a three.js page (0.160.0, loaded from jsDelivr, so it needs internet).

- **The land**: hex tiles raised by elevation, coloured by biome, with snow-capped peaks and translucent water.
  - Trees thin out as wood is cut, and old forest is darker and taller.
  - Rocks, copper, obsidian, berry bushes and reeds appear where those resources are, and standing stones ring the essence.
- **Buildings**: huts, fires with glowing flames, farms with crops, markets with awnings, and stores.
- **Living things**: people in their own colours (children smaller) and deer, rabbits, boar and wolves. All of them move smoothly between turns.
- **Light**: day and night move the sun and sky, and winter pales the sky.
- **Following someone**: click a person to follow them. A panel shows their action and words, body, inventory, recipes, plan, thought, journal, beliefs, intention and what's on their mind. An event feed runs at the bottom left.
- **Live and replay**:
  - Live (`/3d` on the server): Pause/Resume and the speed button control the world itself.
  - Replay: play, speed and scrub through the run.
  - URL parameters `?frame=N` and `?follow=<person id>` open a specific moment.
- **Models (milestone 16, extended 14 Nov 2026)**: CC0 glTF models from three of Kay Lousberg's KayKit packs, packed
  into `viewer/assets/nature.json` (3 MB, each pack's texture stored once) and embedded in every 3D page:
  - **Medieval Hexagon Pack 1.0:**
    - wild trees, stumps and rocks;
    - buildings in the owner's band colour (band 0 blue, 1 red, 2 green, 3 yellow): a hut is a round tent, a
      storehouse a small timber house with crates, a sack and a barrel outside, a granary a windmill, and a market a
      market stall;
    - a farm is a grain field.
  - **Dungeon Pack 1.1:** furniture for build-grid pieces (a bed frame, a chest, a table for the workbench, a shelf
    for the rack).
  - **Resource Bits 1.0:** what a station makes, stacked beside it (planks by the workbench, bricks by the kiln, copper
    bars by the smelter, cloth by the loom).

  More details:
  - Replays record each person's band (children take a parent's).
  - Anything with no model (fires, walls, floors, roofs, hearths) is still drawn from primitives. So are all
    buildings when the bundle is missing. A building's chosen material doesn't change its model.
  - Repack with `python -m civsim.sim.assets pack --hex <Hexagon Assets/gltf> --res <ResourceBits Assets/gltf>
    --dungeon <Dungeon Assets/gltf>`. The packs' licences are in `viewer/assets/KAYKIT_LICENSE.txt`.
- **Tested**: rendered in headless Chrome (SwiftShader), checked by screenshot at several moments of a 300-turn fantasy run. Unit tests cover the `/3d` route and the 3D replay page. I haven't tried it on a real GPU browser, mouse interaction included.

## Materials, weather and fire (milestone 15)

```bash
python -m civsim.world.gen -o runs/kindling.json --seed 7 --fire     # frontier map plus materials, weather, fire
python -m civsim.sim.runner --world runs/kindling.json --turns 1500 --seed 1
```

Option A of the materials plan (RimWorld-style): buildings keep their fixed shapes, but each can be made
from a chosen material whose properties decide what happens to it. Mechanics follow the chemistry-engine
rules: elements (fire, rain, wind) change materials and each other; materials never change each other.
All three sections are off unless a world has them (`civsim/world/elements.py`).

- **`materials`**: one row per material: `flammability` (0–1), `strength` (hit points), `insulation`
  (multiplies a hut's rest bonus), `density` (for floating, later). Wood burns and is warm; stone is
  fireproof, strong and cold; clay is fireproof; reeds are warm and burn fastest.
- **Building from a material**: a recipe with `"material": {"slot": "wood", "options": [...]}` lets
  `build` take `material`; the slot's cost is swapped (a stone hut costs 8 stone instead of 6 wood and 2 stone).
  Choice minds get one option per material; planners write `{"do": "build", "building": "hut", "material": "stone"}`.
- **`weather`**: one wind direction and strength (0–2) and rain on or off, changing at random from `world.rng`.
  People see it in their observation.
- **`fire`**: open flames (the `fire` hearth) can spark flammable neighbours, burning buildings spread to
  flammable neighbours, more often downwind. Burning costs hit points each turn; at zero the building is gone
  and its effects are undone (farm tiles revert, storehouse capacity is lost). Rain soaks buildings (they won't
  light for a few turns) and can put fires out. `douse` lets a person next to a fire try to put it out.
- **Minds**: people near a fire hear of it (`ignited`, `burned`, `extinguished`), which become memories.
  Rule minds douse fires next to them, run to fires within 3 tiles, and once they've seen a material burn
  they gather for a building made of something else. Planners treat a fire next to them as urgent.
- **Viewer**: the 3D view tints walls by material, draws flames and a charred roof on burning buildings, and rain.

Measured (rule minds, `kindling`, 1,500 turns, seeds 1–3): 31–43 fires started, 25–35 put out, 3–8 buildings burned.
People switched to stone after seeing wood burn (5–7 stone huts per run). Survivors with fire vs without, seeds 1–6:
8/36/49/30/59/10 vs 62/14/42/44/9/71 (means 32 vs 40); seed-to-seed spread is larger than the difference,
and no group died out either way. Worlds without the new sections give the same state hashes as before.
Not tried with a real LLM yet.

## Parts and slots (milestone 17)

```bash
python -m civsim.world.gen -o runs/workshop.json --seed 7 --fire --parts
```

Option B, first step: people can shape carried material into **parts** and place them in a tile's **slots**,
alongside the fixed buildings. Off unless a world has a `parts` section (`civsim/world/parts.py`).

- **Shapes** are data: `"log": {"from": {"wood": 2}, "fits": ["ground", "edge", "top"]}`. The generated set is
  log (wood), block (stone or clay), panel (wood or reeds), thatch (reeds or fiber), cord (fiber or reeds; carried,
  not placed) and lump (clay). A carried part is an item such as `stone_block`, with its material's qualities.
- **Slots**: `ground`, `top`, and one `edge_<dir>` per grid direction (6 on hex). A top needs 2 edges under it, and
  an edge holding up a top can't be taken away. Parts go on open walkable ground, on your tile or the next one;
  a building can't go where parts are.
- **Actions**: `shape` (shape, material), `place` (part, slot, optional where), `take` (slot, optional where).
  Choice minds get options for shaping, placing on their own tile (at most 6) and taking; planners get
  `shape`, `place` and `take` steps; the random bot tries them at random.
- **Viewer**: each part is drawn from primitives in its material's colour: stone-block walls along an edge,
  log rows, panels, a thatch cone over the tile, clay lumps.
- **Not yet**: what parts *do*. Shelter, hearth rings, walls and rafts are derived from placed parts in M18–M19.
  Fire doesn't reach parts yet, and rule minds don't place parts.

## Animated people (milestone 21)

```bash
python -m civsim.sim.characters pack <unzipped KayKit_Adventurers_2.0_SOURCE>      # once; already done in the repo
python -m civsim.sim.replay runs/x.jsonl --html3d runs/x_3d.html --characters       # replay with people (+3 MB)
python -m civsim.sim.server --data runs/valley                                        # /3d fetches them
```

People in the 3D view are KayKit Adventurers 2.0 characters (CC0, Kay Lousberg; plan in `docs/characters-plan.md`).
- **Kit** (`viewer/assets/characters/`, 2.2 MB): 4 outfits (Barbarian, Druid, Ranger, Rogue), 7 heads (those plus Mage,
  Knight, Engineer, without hats or helmets) and 12 shared clips. `civsim/sim/characters.py` compacts the pack's glb
  files to only those meshes and clips (4.4 MB raw).
- **Mixing**: all Medium characters share one rig with identical bind poses (checked by a test), so each person is
  one outfit plus any head on one skeleton. For now the outfit and head are picked from the person's id; M22 makes
  them inherited.
- **Animation from actions**: walking or running between tiles, picking up (gather), using an item (craft, shape,
  eat), working (build, place), throwing (hunt, douse), idling and talking.
- **Level of detail**: the 60 people nearest the camera (and whoever you follow) get animated models; the rest stay
  pegs. A ring at each person's feet keeps their colour.
- Without the kit, or if loading fails, the page draws pegs as before.
- Measured: 73 people (60 animated) at 120 fps, the display cap, in the in-app browser on an Apple Silicon Mac.
  Not measured at 200 people or on other machines.

## Inherited looks (milestone 22)

Every person has cosmetic genes (`civsim/evo/looks.py`): skin tone, hair hue and lightness, height, build and
which head they have. Children take each gene from one parent, sometimes nudged, and rarely get a new head.
Founders vary around one band look, derived from the world seed.
- **Cosmetic and neutral by design**: looks never affect survival or behaviour, so they drift like the `hue`
  gene, and how alike two people look reflects how related they are. The one exception is display only: a
  fast-living person (high `metabolism`) is drawn a little leaner, so selection on that gene shows.
- **Changes no run**: looks come from random streams keyed by (world seed, person id), never `world.rng`, and
  aren't part of the state hash. Hashes for hex, frontier, fantasy, evo (300 turns) and kindling (1,500 turns,
  with births) are identical before and after.
- **Viewer**:
  - Skin and hair are repainted on each texture's swatch grid (cell 0,0 is skin, 1,0 hair, in every KayKit texture).
  - Hair genes map onto natural hues only.
  - Height and build scale the body.
  - Children grow from 0.58 of adult height with a 1.3× head; elders grey and stoop over the last third of
    their lifespan; hungry people get thinner.
- **Measured** (rule minds, kindling, 3,000 turns, seeds 1, 3, 5): parents and children look closer than unrelated
  people every time: 0.093 vs 0.148, 0.123 vs 0.187, 0.114 vs 0.169 (`looks.kinship_report`). Heads drift like
  neutral genes: the band's usual head grew from 8 of 12 founders to 45 of 64 by turn 1,980, while rare new
  heads appeared.
- **Checked** in the in-app browser by rendering frames on demand (`window.__civsimRender`): grey elders,
  varied skin and hair, and children's sizes as above. Headless Chrome can't load the people kit (image
  decoding stalls), so it isn't used for this.

## Culture you can see (milestone 23)

What people carry, wear and dress in, derived from the run (`civsim/sim/culture.py`). Like looks, this is display
only: it reads inventories and events on the replay side and never feeds back into the world.
- **In hand** (the rig's hand-slot bones): right hand, the best tool carried (copper or stone axe, spear, flint
  knife, fishing rod); left hand, a bow, or a wand for someone who has cast a spell.
- **Worn**:
  - a hide cloak after a first successful hunt, and a bear hat after 3 kills;
  - a quiver with a bow;
  - a forager's pouches (the Druid's bottle belt) for anyone carrying a basket or with 200+ gatherings.
- **Band style**: each outfit has 4 textures. Most founders share the band's, a third share a second
  household's, and one person has a third. Newborns take their birth parent's style. Talking (6% per talk) and
  gifts (15%) sometimes carry a style home. Rolls use streams keyed by seed, turn and people, so replays agree.
- **From the pack**:
  - The spear is a long arrow scaled 3× (the pack has no spear).
  - The cloak is the Ranger's cape recoloured as hide.
  - The axe is tinted copper for copper axes.
  - The kit is now 2.7 MB, about 3.7 MB as base64 in an embedded replay.
- **Measured** (rule minds, kindling, 3,000 turns):
  - Seed 5: the second household's style grew from 4 of 12 founders to 49 of 103 people; the odd one's style died out.
  - Seed 1: the population fell to 9 by turn 1,000 and one style took over.
  - At turn 2,980 on seed 5: 5 knives, 2 spears, 4 bows and quivers, 9 cloaks, 2 bear hats, 39 with pouches (mostly baskets).
- **Checked** in the in-app browser with on-demand renders: a hunter with knife, bow, quiver, cloak and bear hat;
  a spear carrier in a bear hat; style textures on outfits.

## Smooth terrain

On hex worlds the 3D view draws the land as one continuous surface through the tile centres instead of hex
columns:
- Biome colours blend between tiles.
- The sea and rivers are a single water plane over lowered beds.
- Peaks are jagged and snow-white.
- Trees, rocks, people and animals stand on the interpolated surface.
- Tiles with a building or pieces get a levelled earth pad, as on Valheim's levelled ground.

The simulation is unchanged (still hexes), and square worlds keep the old columns. God-mode clicks map points on
the surface back to tiles.

## Walking around (milestone 25)

The 3D view has four views; the **View** button or **V** cycles through them:
- **Orbit**: drag to orbit, scroll to zoom, right-drag to pan. Arrow keys step turns in replays.
- **Fly**: W/S forward and back along your view, A/D turn, arrows move level, E up, Q down, drag to look.
  - **Speed:** 6 units a second near the ground, rising with your height, so the land passes at about the same pace
    on screen. Shift multiplies it by 4.
  - **The scroll wheel** sets a multiplier from 0.25× to 16×. It's remembered, and the hint line shows it.
  - **Smoothness:** if flying stutters while a live world runs a local model, that's the model sharing the GPU.
    It's smooth when the model is idle. Pausing the world, or the Quality button, helps.
- **Walk**: WASD or arrows at head height, following the land up and down; Shift to run.
- **Ride along**: click someone, then pick this view: the camera follows behind and above them. Drag to look
  around them; Esc returns to orbit.

Checked in the in-app browser by driving the camera from script: walking forward 4.8 units climbed 0.6 with the
land and stayed at eye height; fly rose with E; ride-along sat 2 units behind and 1.15 above its person.

## God mode (milestone 26)

In a live world (`python -m civsim.sim.server`, then `/3d`), the **God** button opens a toolbar:
- **Rain** and **Clear sky** (worlds with weather);
- **Fire** and **Douse**: click a building (worlds with fire; stone won't light);
- **Food**: click a tile and 5 berries appear;
- **Move**: click a person, then a tile;
- **Bless**: click a person, then Bless to fill their belly, health and energy;
- **Step a turn** while paused.

Every power goes to the server as `{"god": {...}}` and the world checks it like an action (`civsim/world/god.py`).
People nearby, or everyone for weather, get a `god_*` event and remember something strange: "Berries appeared at
12,7 where there were none." Interventions don't touch `world.rng`, but a run that had them is reproduced from
its log, not its seed; `/status` counts them under `interventions`.

## Playing as a person (milestone 27)

In a live world, click someone and press **Play as ...**:
- The camera rides along behind them, and a panel lists what they can do right now, grouped (needs, move, gather
  and hunt, make, people, trade). These are the same options the model minds choose from.
- **Say something** sends your own words to someone next to you.
- If you don't choose before the turn, they act on their own (the rule bot's habits), as slow model minds do.
- Tick **the world waits for me** to hold the clock up to 30 s each turn for your choice.
- **Stop playing** gives them back to their own mind.

They keep their memories, feelings and relationships; only who decides changes, and others treat them as before.
Under the hood:
- `civsim/mind/backends/human.py` is the player-controlled mind.
- `GET /player` returns the person, their options and what happened to them lately.
- `/control` takes `{"play": {"as" | "choose" | "say" | "wait" | "release": ...}}`.
- Checkpoints keep the game: a resumed run keeps the player's person and pending choice.

## Bigger worlds with several bands (milestone 28)

```bash
python -m civsim.world.gen -o worlds/realm.json --seed 8 --width 96 --height 72 --founders 10 --bands 4 --fire --build --magic
python -m civsim.sim.server --data runs/realm --world worlds/realm.json --tick 1
```

- `--bands N` places N founding bands in camps far apart (at least a third of the map's shorter side), each with
  a hut and a fire. Founders know only their own band.
- Each band has its own look (M22) and dress (M23), so bands look different and drift apart.
- Rivers, islands and starting animals scale with the map's area. Single-band worlds generate exactly as before.
- `worlds/realm.json` is 96×72 (6,912 hexes) with 4 bands of 10.
- **Speed**: the animal update compared every animal with every other one and with every person, and observations
  scanned every animal. Both now use an exact spatial index (same hashes on all worlds). 1,000 rule-mind turns:
  64×48 went from 21 s to 10 s, 96×72 from 36 s to 13 s.
- **Measured** (rule minds, 2,000 turns, map seeds 7–9):
  - 64×48 with 3 bands of 10: 75, 125 and 5 alive.
  - 96×72 with 4 bands of 10: 62, 134 and 50 alive.
  - Usually 2 to 4 bands survive. The single camp on the 96×72 seed-7 map had died out by turn 1,000.

The building-system plan (Valheim-style pieces, levels, rooms, stations, blueprints, a player build mode) is
in `docs/building-plan.md`.

## Building in storeys (milestone 29)

```bash
python -m civsim.world.gen -o worlds/realm.json --seed 8 --width 96 --height 72 --founders 10 --bands 4 --fire --build
```

The build grid (`civsim/world/build.py`; plan in `docs/building-plan.md`). A world opts in with `"levels"` in its
`parts` section; M17 worlds keep their single-level slots.
- **Pieces**:
  - post, floor, wall, door, roof, stairs, hearth, bed and chest;
  - each made from a choice of materials (`shape` makes e.g. a `stone_wall`);
  - placed with `place` (`slot`: floor, wall_<dir>, centre or roof; `level`: 0-3).
- **Slots**: each tile has, per storey, a floor, a wall on each edge, a centre and a roof. A wall between two
  tiles is one wall, whichever side placed it.
- **Structural integrity**:
  - Ground pieces have support 1.0. A piece gets the best of a supporter's support minus a loss that depends on
    its material and on whether it's held from below ("up") or beside ("side").
  - Wood spans about 4 tiles as an upper floor. Stone stacks 4 storeys high but barely spans. Reeds stand 3
    storeys at most.
  - A piece under 0.1 is refused with a reason, e.g. "it wouldn't hold: an upper floor needs walls or a post
    below it, or a floor next to it".
- **Collapse**: taking a support away brings down whatever it was holding. The fallen pieces become rubble
  (half their material, gatherable), and the people nearby and the owners remember it.
- **Minds**:
  - Choice minds get placing options with the storey ("east wall, ground level").
  - Planners get `level` on place and take steps, and their prompt explains storeys and support.
  - The random bot tries storeys 0-2.
  - Rule minds don't build yet (M32).
- **Viewer**: pieces stacked by storey: full-height walls, doors with an opening, hex floors, pyramid roofs,
  posts, stairs, a hearth with a flame, beds and chests, each in its material's colour.
- **Not yet**: walls don't block walking, and fire doesn't spread through pieces. Both come with rooms in M30.

## Rooms, warmth and winter (milestone 30)

What a building does is derived from its pieces (`civsim/world/rooms.py`):
- **Rooms**: cells that are floored (ground or a floor piece) and covered (a roof or the floor above), joined
  where there's no wall, and closed on every outside edge by a wall or door. At most 12 cells.
- **What a room gives**:
  - **comfort**, used as the rest bonus: 1 for shelter, +1 for a bed, +1 for a hearth;
  - **warmth**: the insulation of its walls and cover, +1 for a hearth, -0.1 per door;
  - **smoke**: a hearth in a room with no door fills it with smoke. The hearth then gives no comfort, and resting
    there sometimes costs health.
- **Chests**: each standing chest adds 5 to its owner's carrying capacity.
- **Walls block walking; doors don't.** Rule minds and planners see walls in view and route around them.
- **Fire through pieces**:
  - Hearths spark flammable pieces on their tile and the next one.
  - Burning pieces and buildings spread fire to each other, faster downwind.
  - Rain soaks exposed pieces.
  - Burned pieces are gone, and whatever they held up may collapse.
  - `douse` works on pieces.
- **Climate** (a `climate` section, added with `--build`):
  - Winter nights hurt anyone not sheltered by a room, a hut or an open fire, by 1 health, or 2 if they're
    soaked from rain. Cold never takes health below 1: it weakens, and hunger or wolves finish the job.
  - Rule minds walk to shelter on cold nights if it's within 4 tiles.
- **Minds**:
  - Observations carry `shelter` (room, hut, fire or none), `wet`, the room's comfort, warmth and smoke, and
    whether it's a cold night.
  - Prompts say where the person is ("indoors (comfort 2, warmth 1.9)").
  - Cold, soaking and smoke become memories.
- **Viewer**: smoke rises from hearths.
- **Tuning, measured** (rule minds, 64×48, 3 bands, 2,000 turns, four run seeds; mean survivors):
  - No climate: 94.
  - First version: 53. Soaked people rested worse, and rule minds walked up to 12 tiles to shelter every winter night.
  - Final version: 90.5. Wetness only matters in the cold, cold can't kill, and the shelter detour is 4 tiles.
    No one died of cold, and there were about 500 cold hits per run.
- **Not yet**: fixed buildings stay in new worlds until rule minds can build rooms (M32). Retiring them now
  would leave the bots no shelter.

## Stations and crafting chains (milestone 31)

Added with `--build` (`civsim/world/stations.py`, data in `civsim/world/gen.py`):
- **Stations are pieces** in a tile's centre slot: workbench, kiln, drying rack, smelter and loom. A recipe with a
  `station` can only be made within 2 tiles of one. An open fire or a hearth counts as "fire". A burning station
  doesn't count.
- **Chains**:

  | Recipe | Station | From | Makes |
  |---|---|---|---|
  | planks | workbench | 2 wood | 3 |
  | charcoal | fire or hearth | 3 wood | 2 |
  | bricks | kiln | 2 clay, 1 charcoal | 3 |
  | leather | rack | 1 hide | 1 |
  | cloth | loom | 3 fibre | 1 |
  | copper | smelter | 2 copper ore, 2 charcoal | 1 |

  Each is discovered by doing (planks after gathering wood 20 times, leather after 2 hunts, and so on) and can be
  taught.
- **Refined materials make better pieces**:
  - planks span further than wood (side loss 0.12 vs 0.2);
  - bricks don't burn and insulate well;
  - leather and cloth make warm beds.
  They're new rows in the materials and support tables, so nothing else changes.
- **Minds**:
  - Rule minds that want a recipe needing a station make one from what they carry, or gather for it, then place
    it on their tile.
  - Planners are told to go to a station or make one.
  - Prompts and options say where things are made and how many.
- **Viewer**: stations are drawn (a bench, a clay dome with a glow, a drying frame, a smelter with a chimney, a
  loom); bricks, planks, leather and cloth have their own colours.
- **Measured** (rule minds, 64×48, 3 bands, 2,000 turns, two seeds):
  - Workbenches placed: 5 and 3. Drying racks: 3 each.
  - Planks made: 6 and 3. Charcoal: 7 and 29. Leather: 1 and 4.
  - No bricks, cloth or copper.
  - No placing or crafting was refused. Population: 113 and 81 alive.
  - Rule minds have nothing to use refined materials for until they build (M32), so use stays light.

## Chunked worlds (W2 of `docs/world-scale-plan.md`)

```bash
python -m civsim.world.gen -o worlds/big.json --seed 8 --width 192 --height 144 --founders 10 --bands 4 --fire --build --chunked
```

`civsim/world/chunkgen.py`:
- **Terrain from the seed**: every tile's terrain and height are a pure function of (seed, x, y) plus a few
  cut-offs, so any 32×32 chunk can be built on its own.
  - Noise is hashed from lattice coordinates.
  - A coarse whole-world pass (every 4th tile) fixes sea level, hills, peaks and moisture bands once, standing in
    for the old per-map percentiles.
  - Rivers are a thin band of a meandering noise, and islands are bumps rising from the sea.
- **Small files**: a chunked file keeps `chunks` (seed, size, cut-offs) and a `delta` of tiles that differ from
  what the seed makes, not the map. Standing stones are terrain deltas. `chunkgen.delta(world)` gives the
  resource changes for saving.
  - Measured: 64×48 and 192×144 files are within 30% of each other, while the written-out map grows with area.
- **Loading**: a chunked file is rebuilt from the seed. In W2 every chunk is built up front; W3 adds dormant chunks.
- **Checked**:
  - A chunked world and its twin with the map written out play *identically* (same state hash after 300 turns).
  - Each chunk computes alone to the same tiles as the whole map.
  - The land mix stays close to the old generator's (about 38% sea).
  - Survival with rule minds (96×72, 4 bands, 1,500 turns, 3 maps): 75, 9 and 21 alive on chunked maps, against
    20, 16 and 66 on the old generator's. The seeds vary as much as the generators do.
- **Trade-off**: rivers are segments that don't always reach the sea, because nothing is traced across the map.

### Dormant chunks (W3)

With `--chunked --dormant` (`civsim/world/dormancy.py`), only the parts of the world near people run:
- **The active set**: chunks within 1 chunk of a living person, and chunks with fire burning.
- **Sleeping**: a chunk outside the active set for 20 turns goes dormant, and ecology stops growing its tiles.
- **Waking**: when someone comes near, the chunk catches up once for the turns it slept.
  - Growth is replayed event by event (geometric waiting times per tile, resource and season), from the chunk's
    own random stream keyed by (seed, chunk, from, to), never `world.rng`. A long sleep costs only the growth
    that happened, and runs reproduce.
  - Cultivated timers catch up exactly.
- **Measured**:
  - A depleted chunk asleep for 200 turns, then caught up, regrew 1,803, 1,754 and 1,791 units on three seeds,
    against 1,814, 1,811 and 1,803 when run every turn.
  - 192×144 with 4 people: 19 of 30 chunks asleep, ecology grows 11,264 of 27,648 tiles, 26.4 → 20.1 ms a turn.
- **Animals (W4)**: in a sleeping chunk, animals become counts per species, so nothing about them runs per turn.
  - On waking, a population model steps the counts forward 10 turns at a time. Grazers grow logistically
    toward what the chunk's habitat carries (about twice the starting density). Wolves eat at most a tenth of
    the prey per step and need about 8 prey each. Survivors are placed back on their habitat, using the
    chunk's own stream.
  - An animal that wanders into a sleeping chunk joins its counts. Migration counts held animals, so
    species don't respawn while asleep.
  - A chunk settles at about 33 deer, 23 rabbits, 16 boar and 8–9 wolves.
- **Measured (W4)**:
  - 192×144 with 4 people, after 350 turns: 12 of 30 chunks asleep. 2,886 animals run and 1,069 are held as
    counts, against 4,085 running without dormancy. Turns take 44.1 ms, against 73.5 ms.
  - Effect on people (96×72, 4 bands of 10, 1,500 turns, 3 maps, dormancy on vs off):
    - Maps 7 and 8 are identical, because 40 people keep almost every chunk awake.
    - Map 9: 18 alive against 21, with the same 3 deaths by attack and 18 attacks. Waking chunks don't drop
      wolves on people.

### Chunk-backed tiles (W5)

In a world made with `--dormant`, `World.tiles` is a `TileStore` (`civsim/world/tilestore.py`): only awake
chunks hold Tile objects.
- **Building**: reading a tile builds its whole chunk from the terrain rows (which come from the seed) plus that
  chunk's saved changes. Terrain lookups (`World.terrain_at`, `walkable`, animal habitats) read the rows and
  never build anything. Neighbour lists fill in as they're asked for.
- **Packing**: when a chunk sleeps, its tiles are packed into only what differs from fresh (resources, caps,
  regrowth timers, a building) and dropped. Every dormant world now starts with all chunks asleep; the first turn
  wakes the ones near people, so far tiles are never built at all.
- **Snapshots** list built tiles and changed sleeping ones. A tile left out is exactly what its terrain starts
  with, and both viewers fill it in from `meta.terrain_resources`.
- **Measured**:
  - Lazy and built tiles play the same game: identical tiles, people, animals and buildings after 300 turns.
  - 512×384 with 4 people (kept fed, no ageing), 1,500 turns:

    |                      | Built tiles | Lazy tiles |
    |----------------------|-------------|------------|
    | Tiles held           | 196,608     | 30,720     |
    | Peak memory          | 614 MB      | 418 MB     |
    | Checkpoint           | 28.4 MB     | 8.6 MB     |
    | Time per turn        | 101 ms      | 102 ms     |

    Memory is flat after turn 500. About 200 MB of the rest is two fixed-size geometry caches
    (`protocol/geometry.py`); they don't grow with the map.
- **Not yet**: startup takes 14 s at 512×384, because the terrain rows are still computed for the whole map
  up front (W2).

### Viewer chunks and the minimap (W6)

The 3D viewer draws hex maps in chunks (`viewer/world3d.html`):
- **Detail rings**:
  - Every chunk has a coarse surface through every 4th tile.
  - Chunks within about 135 units of the camera get the full surface; normals come from each tile's six
    triangles, so they agree across chunk edges.
  - Chunks within about 100 units get decor (trees, rocks, berries, reeds).
- **Building and disposal**: two chunks are built per frame, nearest first. Chunks the camera has left (with 25
  units of slack) are disposed.
- **Decor redraw**: on a new turn, only chunks whose tiles changed redraw their decor. The old full redraw also
  leaked instance buffers on every frame change.
- **Shadows**: the sun and its shadow box follow the camera instead of covering the whole map.
- **Minimap** (bottom right, on maps of 48×36 and up; M shows or hides it): terrain, people, fires and where the
  camera is. Click to go there. In a live world, chunks that are asleep are dimmed.
- **Server**:
  - `GET /chunks` says how the map is split and which chunks are asleep or hold built tiles.
  - `GET /chunk?cx=&cy=` returns one chunk's terrain and current tiles, read without waking or building it.
  - Frames already carry only changed tiles; with W5, sleeping tiles are left out of them too.
- **Measured** on 512×384 (40-turn replay, in-app browser):

  |                               | Before W6        | W6                       |
  |-------------------------------|------------------|--------------------------|
  | Decor instances               | 158,607          | 67,245                   |
  | Moving one turn               | 243 ms           | 34–42 ms                 |
  | Render while panning          | 5.9 ms (60 views) | 3.3 ms (1,818 frames)   |

  - While panning, 1 of 1,818 frames went over 33 ms (40 ms worst).
  - Over nine passes across the whole map, GPU geometries hold at 483–486. The JS heap swings with garbage
    collection and settles at 203 MB.
  - Long scrub jumps take 51–57 ms once warmed up; the first visit was up to 355 ms.
- **Not measured**: frame rate in a visible browser window. The in-app pane was hidden, so frames were timed by
  calling the renderer directly.

### Renderer upgrade (H0)

The first step of the hyper-real walk view track (`docs/detail-plan.md`). The 3D viewer now runs on three.js 0.187.0:
- **Vendored** in `viewer/vendor/three/` (MIT licence included), never fetched from a CDN.
  - Replay pages embed it gzipped (about 1 MB more per page), so saved replays work offline and can't break
    when a CDN changes.
  - The live server serves it from `/vendor/three/`.
  - `civsim/sim/vendor.py` does both.
- **WebGPU** where the browser has it, with three's WebGL2 backend as the fallback. `?renderer=webgl` forces the
  fallback.
- **Quality presets**: the Quality button cycles low, medium and high, and remembers the choice; `?quality=` sets it.
  - **Medium** is what the viewer always drew.
  - **Low** halves the pixel ratio and shadow map, and draws detail and full-model people over a shorter range.
  - **High** doubles the shadow map and draws further.
- **Frame counter** in the toolbar: frames per second, our CPU time per frame, renderer and quality. F hides it.
- **Found on the way**:
  - The newer renderer keeps every object it has drawn until the object is disposed. The viewer now releases
    everything it drops (buildings, pieces, animals, people, chunks); before that, render objects grew by about
    320 per pass across the map.
  - Making and freeing GPU objects per chunk is what it's slowest at, so decor meshes are pooled.
  - Skinned people only animate when the renderer's own loop advances its frame, so the viewer's loop runs through
    `setAnimationLoop`. Without that, everyone stood in a T-pose.
- **Measured** on 512×384 (in-app browser on Cameron's Mac, 1200×750; frames rendered back to back, waiting for the
  GPU once at the end):

  |                                   | Before H0 (0.160, WebGL) | H0, WebGPU | H0, WebGL2 fallback |
  |-----------------------------------|--------------------------|------------|---------------------|
  | Panning across the map, per frame | 8.2 ms                   | 4.6 ms     | 9.4 ms              |
  | Worst CPU frame while panning     | 30 ms                    | 8.4 ms     | 48 ms               |
  | Still camera, per frame           | 2.8 ms                   | 2.5–2.8 ms | 2.9 ms              |

  - Screenshots from the same camera match the old viewer, people's idle animation included.
  - GPU geometries hold flat while panning, and the JS heap falls back after collection.
- **Not measured**: frame rate in a visible window. The pane was hidden, so frames were timed directly.
- **Not done**: the WebGL2 fallback is slower than before while panning. It's only used where WebGPU isn't
  available.

### Hero bubble (H1)

In the **walk** and **ride-along** views, the land near the camera gets a close-up treatment. Map views keep
their old look. `?hero=1` forces the bubble on, and `?hero=0` turns it off.
- **Ground**: a detailed surface every 0.32 units, in patches of 8×8 tiles, with small bumps.
  - It's sampled from the same triangles as the chunk surface and sits 2–6 cm above it, so its edges need no
    stitching.
  - Normals come from a border of samples, so they agree across patch edges.
  - A shader material varies the biome colour with noise: dry and dark patches, a fine grain like blades, earth,
    and rock on slopes.
  - One patch is built per frame, nearest first, and patches the camera has left are released.
- **Light**:
  - A sky with drifting clouds (three's `SkyMesh`), whose prefiltered copy lights the scene. It's rebuilt when the
    sun moves.
  - Cascaded shadow maps (3 cascades).
  - Ambient occlusion (GTAO) at half resolution on medium and full on high; none on low.
  - ACES tone mapping.
- **Fog**: range fog swallows the bubble's edge, so map view fades out beyond it. A little mist lies in low
  ground, building up with distance.
- **Rain** keeps map view's grey sky and fog, with no bright sky light.
- **Quality**: the bubble's radius is 40, 65 or 90 units on low, medium and high.
- **Measured**: walking a straight line through a 128×96 world at 2400×1500 pixels, in-app browser on Cameron's
  Mac:

  | Quality       | Per frame  | Worst frame | Detail patches |
  |---------------|------------|-------------|----------------|
  | Low           | 6.8 ms     | 14 ms       | 36             |
  | Medium        | 8.6–9.2 ms | 24–30 ms    | 69             |
  | High          | 10.7 ms    | 38 ms       | 104            |
  | Map view, same path | 7.2 ms | 140 ms (leaving the bubble) | – |

- **Found**: the renderer's post-processing re-renders its scene pass once per renderer frame. That frame only
  advances in its own loop (as skinning does, H0), so test hooks and benchmarks advance it themselves.
- **Textures** (Poly Haven, CC0; sources in `viewer/assets/textures/SOURCES.md`; 4.9 MB):
  - Six ground types (grass, forest floor, earth, rock, sand, snow), with colour and normal maps blended per
    terrain. Rock appears on slopes.
  - Each texture is sampled twice, at two scales and rotations mixed by noise, so the tiling doesn't show. Its
    colour is pulled halfway toward the biome colour, so meadows stay green.
  - A photographed partly cloudy sky (HDRI) lights the scene, turned so its sun is where ours is.
  - The live server serves them. Replays embed them only with `--textures` (about +6.5 MB); without them, the
    walk view uses the procedural ground.
  - They cost about 4 ms a frame at medium (12.6–12.9 ms against 8.6–9.2 ms).
  - WebGPU allows 16 textures per shader, so the twelve maps sit in two texture arrays.
- **Not done**:
  - The worst frames on medium and high (24–38 ms) aren't from building patches; they're not yet traced.
  - Grey rocks look a little blue under the sky's light.

### Emotions with causes (P1 of `docs/mind-plan.md`)

People feel things about something. `civsim/mind/emotions.py`:
- **What's felt:** gratitude toward whoever gave them food, fear of the wolf that attacked them, pride in their
  first hut, grief for someone who died, anger at a broken promise.
- **Ongoing states:** loneliness after time alone, worry when hungry with nothing to eat, dread of winter without
  shelter.
- **How:** each event is judged against what the person needs and how they stand with the people involved.
  Personality sharpens some feelings, so a cautious person feels fear more strongly.
- **Fading:** each emotion has its own half-life, so grief lasts days while joy passes in hours.
- **Mood:** colours it.
- **Prompts:** the plan and journal prompts say what the person feels and why: "Lelu feels grateful to Denel (Denel
  gave me 2 fish for nothing)…".
- **Mind tab:** the person panel in the 3D viewer has a **Mind** tab with feelings, intensity bars and causes, plus
  mood, wants, beliefs, likes, people, promises, the journal and what's on their mind.
- **Hashes:** emotions are deterministic and model-free. Rule bots have them too, and old worlds' hashes are
  unchanged, since bots don't act on mood.

### Beliefs, values, a creed and a life story (P3 and P4 of `docs/mind-plan.md`)

- **Beliefs** (`civsim/mind/beliefs.py`) record:
  - how sure the person is;
  - where the belief came from (lived it, told by someone, or worked it out);
  - when it formed, and a history of its changes.

  The nightly reflection makes up to 4 small edits (new, stronger, weaker, revise, drop) instead of rewriting the
  list. A firmly held belief weakens before it can be dropped. The reflection asks for beliefs specific to the person,
  about named people, places and events, not general sayings.
- **Values:** eight (survival, kin, fairness, generosity, knowledge, freedom, tradition, comfort), seeded from
  personality. Events nudge them (a gift raises generosity, starving raises survival), and the reflection can shift
  one with a reason. They move quickly for now, while we test.
- **Creed:** every 3 days, the person's outlook in their own words, kept with its history.
- **Life story** (`civsim/mind/story.py`):
  - every 7 days of journal become a chapter with a title, written in the background;
  - the reflection sees the story so far and the last two entries, and is asked what was new today;
  - the plan prompt carries the latest chapter.
- **Mind tab:** shows the creed with earlier creeds, values as bars with the last shift and its reason, beliefs with
  how sure, where from and what last changed, and the story.
- **On qwen2.5:7b** (Denel, from the live checkpoint):
  - Beliefs gained reasons, and one was revised with a reason ("Winter preparations are critical" became "Storing
    enough food for the winter is critical", because "I need more than just shelter").
  - Survival, then comfort, rose with stated reasons.
  - Creed: "Live with purpose, help those you care about, and adapt to the world around you."
  - A chapter called "Building Our Shelter".
  - Journals still read like chore lists: a limit of the 7B model.

### Goals people choose (P2 of `docs/mind-plan.md`)

Planner minds choose what they want. `civsim/mind/goals.py`:
- **Aspiration:** one sentence on what they want from life, in their own words. They keep it, sharpen it or change
  it, and earlier ones are remembered.
- **Projects:** up to 3 things they're working toward over days. Each has a reason, and they can mark one done or
  drop it with a reason. Nothing suggests what to want.
- **Plans** say which project they serve, so the Mind tab can show how often each was planned for.
- **Interruptions:** hunger or exhaustion interrupts a project without erasing it ("Afterwards, get back to…").
- **The nightly reflection** sees the projects, what they set out to do that day, and last night's resolve. It's
  asked whether the resolve was kept, so follow-through is recorded.
- **The plan prompt** leads with the aspiration and projects. Recipe checklists appear only for things the goals
  mention; everything else is one line, which ends the cheapest-recipe loop ("craft a fiber bed" six plans in a
  row).

`python -m civsim.sim.mindstats runs/<run>/run.jsonl` measures how human the minds read: journal repetition, how
specific beliefs are, belief overlap between people, plan variety, projects and follow-through.

Before P2, on the live pair (279 turns): no projects, 12% and 0% specific beliefs, and belief overlap 0.13. Journal
repetition by exact word trigrams is low (0.04, 0.01): entries repeat their sense in new words, so that measure
understates sameness.

### Work and rest animations

People use clips from **KayKit Character Animations 1.1** (CC0, Kay Lousberg), which is made for the same skeleton
as their bodies, so nothing is converted. 23 clips (754 KB) are merged into the people kit with:

```bash
python -m civsim.sim.characters animations <unzipped KayKit_Character_Animations_1.1 folder>
```

| What they're doing | What you see |
|---|---|
| gathering wood / stone, flint, ore / roots, clay | chopping / pickaxing / digging |
| gathering fish | casting a line, then waiting with it |
| gathering berries, fiber, reeds | picking up |
| resting | sitting down by day, lying down at night |
| crafting / shaping / building and placing | hammering (cords, nets and baskets: hand work) / sawing / hammering |
| inventing / casting | working / spellcasting |
| hunting | bow release if they carry a bow, a throw if not; sneaking while closing in |
| talking, offering a trade | a wave, then talking |
| inventing, learning, trading or hunting successfully | a cheer |

Anyone sitting or lying stands up before doing something else.

### Screen layout (3D viewer)

- **One grid:** the toolbar, god bar, person panel, feed, play panel and minimap each have a cell of one HUD grid
  over the 3D view, so nothing overlaps. If the toolbar wraps, the rest moves down, and the person panel ends
  above the bottom row. Empty cells let clicks through to the world.
- **Frame counter:** sits on the minimap.
- **Ride along:** the camera looks over the person's right shoulder from a little above. They sit just below the
  middle and left of centre, clear of the play panel, and their name tag is hidden. On a portrait screen the
  camera moves in behind them.
- **Minimising:** the play panel, person panel and feed each have a – button.
  - The play panel folds to its status line, the person panel to their name and what they're doing, and the feed
    to its header. + brings them back.
  - **H** (or the **Hide panels** button) hides every panel except the toolbar.
  - Your choices are remembered.
- **Phones (760 px wide or less):** one column. While you're playing, the person panel steps aside, since the play
  panel shows the same state.

## Geography: plates, rivers and climate (T1-T3)

```bash
python -m civsim.world.gen -o worlds/big.json --seed 6 --width 160 --height 120 --founders 8 --bands 2 --geo --fire --build --magic
```

`--geo` makes the land with cause and effect (`civsim/world/geo.py`). The whole-world physics runs once, on a
coarse grid (every 4th tile), and is stored in the world file. Every tile is then a pure function of that field,
so any chunk on its own matches the whole build.
- **Shape (T1):**
  - **Plates by seed:** one continent, two across a strait, or an archipelago. `--shape continent` always gives one.
  - **Ranges:** ridged noise raises mountain ranges where plates converge, and warping bends the coasts.
  - **Erosion:** stream-power erosion carves valleys.
  - **Height in metres:** sea level is 0. Mostly low ground, hills above 1,100 m, peaks above 2,000 m, and a shelf
    before the open sea.
- **Water (T2):**
  - **Lakes:** every basin fills to its spill height; basins of two or more coarse cells become lakes at that level.
  - **Rivers:** water drains down the flood's tree, so rivers start high, merge, widen, run through lakes and reach
    the sea.
  - **Waterfalls and deltas:** drops of 140 m make waterfalls, and big rivers end in marshy deltas.
- **Climate (T3):**
  - **Temperature** falls to the north and with height.
  - **Rain:** a prevailing wind (east or west by seed) brings rain from the sea, and ranges cast a rain shadow.
  - **Rivers** swell with the rain.
  - **Biomes** follow temperature and rain: about a third of the land is forest (forest, old forest, taiga). Deserts
    sit in rain shadows. Tundra, glaciers and alpine meadows are in the cold north and the high ground, with a rare
    hot spring by the mountains.
- **New terrain:** open sea, lake, waterfall, alpine meadow, tundra, glacier, taiga, desert, hot springs. Animals
  live in the new biomes too.
- **Old worlds:** worlds made without `--geo`, and the old generator, are unchanged.
- **Seeing it (T5):** replays and live worlds of geo worlds carry each tile's height in metres. The 3D view draws
  the land from it:
  - **Height:** exaggerated, so a 2,000 m peak stands about 13 tiles tall.
  - **Rock and snow:** bare rock where slopes are steep, snow above a snowline that drops to the north.
  - **Water:** each lake at its own level, rivers stepping down to the sea, waterfalls as white water.
  - **Distance:** less fog, so ranges show on the horizon.

  Not done from the plan: four vertices per tile near the camera, and waterfall spray. The land is smooth through
  tile centres.

## Height in the rules (T4)

In geo worlds (`civsim/world/height.py`):
- **Climbing:** a step up of 60 m or more costs an extra point of energy.
- **Cliffs:** a rise of more than 350 m in one step can't be climbed. Everything else can, peaks and glaciers
  included.
- **The cold:** where it's freezing (high, or high and north), people who aren't sheltered and carry nothing warm
  (hide, leather, cloth) lose a point of energy and a point of health every 4 turns, down to 1 health.
- **Sight:** one more tile of vision per 350 m above 200 m, up to five more. Observations report `altitude_m`.
- **Measured:** rule bots on a 160×120 geo world, 3 seeds × 600 turns, ended with 40 alive with the rules against
  41 without (25 deaths against 27). There were 977 climbs and no one froze, since rule bots don't go up into the cold.

## Landmarks, awe and names (T6)

Geo worlds pick their remarkable places when they're made (`civsim/world/landmarks.py`): the two highest peaks, the
biggest lakes, the tallest waterfalls, the mouth of the greatest river, the largest old forest and glacier, hot
springs and standing stones. Each has a wonder score.
- **Seeing:** a landmark within sight is seen. Big ones are seen from afar: a peak from 14 tiles further than
  ordinary sight, a glacier 9, waterfalls and lakes 5. Seeing one brings awe in proportion to its wonder and a
  strong memory; reaching it brings joy and pride ("I stood on the summit").
- **Naming:** whoever has seen a landmark their band has no name for can name it (`name_place`). Rule minds use a
  name in their band's own style ("Mount Ongoma", "Rogoon Water"); planners write their own (a `name` step, and a
  replan when they first see something remarkable). Names belong to bands, so one lake can have several.
- **Telling:** when people talk, the speaker passes on up to two named places the listener has no name for, with
  where they are. Rule minds set out to see places they know of when they're fed and rested: up to 25 tiles away,
  and peaks and glaciers only with something warm.
- **The 3D view:** named places are labelled where they stand, with other bands' names under them, and shown on
  the minimap.
- **Measured** (rule bots, two 160×120 worlds × 2 seeds × 1,500 turns):
  - **Named:** 5–8 of 12 landmarks per run, with 4–16 tellings.
  - **Visited:** 3–9 visits per run.
  - **Survival:** about the same with and without landmarks.
  - **Not met: range.** The plan's target was that people range measurably further. They don't: about 14–19 tiles
    from home with landmarks against 13–28 without, noisy because many die over 1,500 turns on these worlds.
  - **An early version that sent people to any place they knew of killed everyone,** through the cold on peaks and
    hunger on long trips.

## Building: uses, bridges, roads, settlements (B1-B3)

Geo worlds also get (`civsim/world/works.py`):
- **Buildings with uses (B1).** People figure each out from experience.

  | Building | What it does |
  |---|---|
  | well | resting within 1 tile restores a point of health |
  | lumber mill | +1 wood per gather within 2 tiles |
  | docks | +2 fish within 1 tile; built on a shore |
  | smithy | items made within 1 tile give back one of their biggest material |
  | watchtower | +4 sight within 1 tile |
  | shrine | magic worlds; built by standing stones; spells cast within 2 tiles use nothing up |

  They use KayKit Medieval Hexagon models (one colour each).
- **Bridges and roads (B2):**
  - **Bridges:** a bridge is built from the bank onto the next river or ford tile (`build` with a `dir`), which can
    then be walked.
  - **Roads:** they wear in where people walk often (12 trips over a tile). A step from road to road costs no energy
    and no climb. Roads show as earth paths in 3D.
- **Settlements (B3):**
  - **Clustering:** rule minds build near their band's oldest building, so camps fill in.
  - **Founding:** when a band has 5 buildings within 5 tiles of each other, a settlement is founded and named in
    the band's style ("Goongostead", "Ulliul's Hearth").
  - **Growth:** it counts its buildings as it grows, and it's labelled in 3D.
- **Measured** (rule bots, 160×120 geo world, 2 seeds × 1,500 turns, with the track against without):
  - **Settlements:** 2 of 2 bands founded one on both seeds.
  - **Roads:** 103–192 road tiles.
  - **New buildings:** 3 wells, a bridge and a watchtower per run.
  - **Survival:** 18 and 3 alive with the track, against 4 and 2 without.
  - **Fewer buildings overall:** 19–22 against 28–32. Building near home and the new spacing rules leave fewer free
    spots.

## Open crafting: designs (K1 of docs/creation-plan.md)

In worlds made with `gen --create`, anything a person makes is a **design** (`civsim/world/designs.py`).
- **What goes in:** 1–4 materials (up to 8 units), plus a form (blade, point, handle, binding, vessel, frame,
  wheel, sheet, cord, weight, lens, figure, ornament, garment, pipe, tool), plus a name.
- **What it does is its traits,** each with a strength of 1–4:

  | Trait | Effect |
  |---|---|
  | cuts | more wood, fiber and reeds |
  | digs | more stone, flint, clay, ore and ochre |
  | catches | more fish |
  | hunts | hunting succeeds more often |
  | floats | cross rivers and lakes (at 3, the sea) |
  | warms | keeps out the high cold |
  | lights | sight in caves |
  | protects | animals hurt less |
  | carries, rolls, holds water, makes music, decorates | recorded now; uses come with K3 and K4 |
- **The maker proposes and the world approves:**
  - a model-minded maker proposes traits, strengths and reasons;
  - each trait needs the right qualities in its materials and a form that can do it;
  - strength is capped by how much of those materials went in (1 + half the units, at most 3), +1 for fine
    materials (crystal, copper, tin, obsidian, leather, cloth, planks, bricks);
  - a design has at most 3 traits.

  Anything over the limits is trimmed and the maker hears why ("a blade can't do that"). The proposal is kept with
  the design. Minds without a model get what the table allows.
- **Using designs:**
  - a design becomes an item, `d:<id>`;
  - `make` builds another from the same materials;
  - talk with `topic: "d:<id>"` teaches it;
  - designing with `base` set makes a new version, and a stronger one is an `improved` event.
- **Planners** get `design` and `make` steps and see their designs by name. World snapshots carry the design
  book.

## Changing the land (K5) and the gallery (K7)

- **K5, changing the land** (geo `--create` worlds; `civsim/world/landwork.py`). `shape_land` works on the tile
  next to you:
  - **dig:** a channel; ground next to water becomes river;
  - **pond:** a pond;
  - **clear:** forest becomes grass, and you get 3 wood;
  - **plant:** a grove, for 2 wood or 2 berries;
  - **dam:** a river tile becomes a pool;
  - **pave:** a road for good on your own tile, for 2 stone.

  Each costs 2 energy.
  - **The record:** the world keeps every change in snapshots and replays, and the 3D view rebuilds the land
    where it changed.
  - **Rule minds** work the land near home: they clear forest crowding the settlement, plant a grove if there's
    no forest near, dig channels toward home, and pave well-used ground. Planners get a `shape_land` step.
  - **Measured:** 1,000 turns made 3 channels and 2 groves. It's modest, and rule minds favour monuments and art.
- **K7, the gallery:** a **Gallery** button (or **G**) in the 3D view, in worlds where people make things.
  - **Firsts:** a timeline of the first invention, song, carving, statue, castle, settlement, named place, cave
    trip, change to the land…
  - **What's been made:** finished monuments with dedications and inscriptions; placed art with its motif and how
    many have seen it; and inventions ranked by how far they spread.
  - **Getting there:** click a monument, artwork or first to fly there.
  - **Built from:** replays record the firsts as they happen; frames carry the design book.
  - **Not done:** showing inventions in people's hands.

## The expanse: a big world with everything on (K6)

`worlds/expanse.json`, made like this:

```bash
python -m civsim.world.gen -o worlds/expanse.json --seed 11 --width 512 --height 384 --founders 9 --bands 6 \
    --geo --fire --build --magic --create --no-hunger --dormant --animal-scale 0.25 --active-margin 0 --arcana
python -m civsim.sim.server --data runs/expanse --world worlds/expanse.json --backend planner \
    --local-model qwen2.5:7b-instruct --small-model qwen2.5:3b-instruct --protagonists 10 --workers 4 --tick 15
```

- **The world:** 512×384 tiles, 28× the realm, with 6 bands of 9 people. It has everything: geography, landmarks
  (25 of them) and caves (6 systems), the building track, open crafting, monuments and art, with hunger paused.
- **The file is 380 KB,** because the land lives in the seed. It takes about 10 s to generate or load.
- **Keeping it fast:**
  - **The cause:** with animals scaled by area there were 23,000 of them, about 72% of each turn.
  - **The fix:** a quarter of the animals (`--animal-scale 0.25`), and only the chunk each person stands in kept
    awake (`--active-margin 0`, new). The rest of the land sleeps.
- **Measured** (rule bots, 1,500 turns):

  | | |
  |---|---|
  | Turn time | 78–330 ms (about the realm's speed per person) |
  | Memory | about 420 MB |
  | People | 54 at the start, 123 at the end (165 born, 96 died) |
  | Settlements | 6, with 5–18 buildings each |
  | Monuments | 12 (6 statues, 3 towers, 2 stone circles, a great hall) |
  | Designs | 422, taught 449 times |
  | Artworks | 486, performed 810 times |
  | Places named | 22 |
  | Road tiles | 1,276 |
- **Not tried yet:** this world with LLM minds live. The command above is ready (`civsim-expanse` in the launch
  config).

## Art (K3)

In `--create` worlds, people make art (`civsim/world/art.py`):
- **Placed works** (carving, figure, painting; a painting needs a pigment) stay where they're made.
- **Jewellery** is carried, and can be given: a gift of art builds trust twice as fast.
- **Songs and stories** need nothing, and are `perform`ed for everyone within 2 tiles.

Every work has a title, what it's about, a motif and maybe a belief.
- **Being moved:** whoever first sees a placed work or hears a performance feels awe toward its maker, and the maker
  feels proud.
- **Motifs spread:** the viewer learns the work's motif. Each band starts with three motifs of its own, so whose
  motifs a band uses shows whose art reached it.
- **Beliefs spread:** the work's belief waits for the viewer's nightly reflection, which may take it up (P6
  through art).
- **Rule minds:**
  - **When:** creative minds make art now and then when they're calm and fed.
  - **What:** paintings with ochre, carvings in wood or stone, jewellery in glass or metal, and otherwise a song.
  - **Content:** titles like "The Moon of Kabe", with a belief from what they value most ("The cold remembers the
    careless").
  - **Performing:** they perform songs when others are near.
- **Planners** get `art` and `perform` steps.
- **The 3D view:** placed works stand where they were made, coloured by motif, with their title and belief up
  close.
- **Measured** (rule bots, 160×120 geo world, hunger paused, 1,500 turns):

  | | Seed 1 | Seed 2 |
  |---|---|---|
  | Artworks | 106 (50 songs, 51 carvings, a few paintings and jewellery) | 31 |
  | Performances | 195 | 11 |
  | Art seen | 962 | 37 |
  | New motifs taken up | 41 | 3 |
  | Designs | 121 | 20 |
  | Monuments | 7 | 0 |
  | Alive | 22 | 7 |

  An early version let making things come before fleeing danger and starting families, and everyone died. Now
  minds only make things when they're calm.

## Monuments and castles (K4)

`--create` worlds have a blueprint library (`civsim/world/monuments.py`):

| Blueprint | Footprint | Stages | What it does |
|---|---|---|---|
| statue | 1 tile | 1, in a chosen material | an inscription and a dedication |
| stone circle | ring of 7 | 1 | — |
| tower | 1 tile | 3 | +6 sight |
| great hall | 4 tiles | 3 | rest bonus for the band |
| town wall | 3 tiles | 1 | animals keep away |
| castle | 7 tiles | 4 | rest, safety from animals, sight |

- **Founding:** one person founds a site where the footprint fits (`found`, with a dedication, an inscription and,
  for statues, a material). Bigger blueprints need a bigger settlement (B3), and a band builds one at a time.
- **Building:** anyone in the band `contribute`s materials the current stage needs, and work (more with something
  that rolls heavy loads, K1).
- **When it's finished:** it stands as a building with real effects, becomes a landmark with its inscription, and
  brings pride and joy to everyone who worked on it.
- **Rule minds:**
  - **When:** when fed and rested, they work on their band's site.
  - **How:** they bring what it needs, gather or explore for missing materials, and make room by putting down
    what it doesn't need.
  - **Founding:** now and then they found the next blueprint, dedicated to a band member, with "…began this, and
    we finished it together".
- **Planners** get `found` and `contribute` steps and see their band's site.
- **The 3D view:**
  - KayKit castle, tower, town hall (great hall) and wall models;
  - a ring of stones, and a statue in its material;
  - scaffolding at sites being built;
  - labels with dedication and inscription, shown up close.
- **Also fixed:** on geo slopes, buildings now sit at the lowest ground under their footprint instead of on a pad,
  so their bases no longer float.
- **Measured** (rule bots, 160×120 geo world, hunger paused, 2 seeds × 1,500 turns):
  - **Monuments:** 9–10 per run, including a castle each, raised by 11–18 people over about 120–190 turns.
  - **Contributions:** 380–430.
  - **Fewer designs:** 4–5 per run, against about 20 before, since monument work takes most free time.

## Tinkering (K2)

- **The `tinker` action:** try materials toward something you want (`want`: a trait), in a form or letting the
  world find the best one.
  - If it works, you get a design; the strongest of what you wanted comes first.
  - If it can't work, nothing is used up and you hear what's missing ("it needs something buoyant").
- **Minds see the trait table** (qualities and forms per trait) in their observation, in `--create` worlds.
- **Rule minds tinker when idle:**
  - **How often:** 35% of idle moments for curious or making-things personalities, or people who value learning;
    8% for others.
  - **What they aim for:** what they need, such as an edge if they cut wood, a float if water is near, a wrap up
    high, a lamp if they know a cave; otherwise something to decorate, make music, carry, catch or protect.
  - **Materials:** they go and gather one with the missing quality.
  - **Names:** in their band's sound ("Lili lamp", "Goon edge").
  - **Spreading:** they teach their designs in talk.
- **Pride:** making something brings pride. Someone else making or improving your design brings more. A tinkering
  failure brings a little frustration.
- **Planners** are reminded they have time to invent, improve or teach.
- **Measured** (rule bots, 160×120 geo world with hunger paused, 1,000 turns):
  - **Seed 1:** 21 designs across 11 traits, taught 15 times.
  - **Seed 2:** only 2 designs.
  - **Not happening:** rule bots almost never make copies or improve designs, since they rarely have the
    materials in hand. Planners can, with `make` and `design` with a base.

## Hunger paused (K0 of docs/creation-plan.md)

`gen --no-hunger` makes a world where nobody needs to eat. The **Hunger** god-mode button (or `{"do": "hunger",
"on": false}` to `/control`) pauses it in a running world, and the same button brings it back.
- **While paused:** fullness stays high, nobody starves, health recovers at its usual pace, and eating still works.
  Energy and rest are unchanged.
- **Why:** it frees people's days for making things (the rest of the creation plan).

## Caves (T7)

Geo worlds have a world below (`civsim/world/caves.py`):
- **Where they are:** a few cave systems per world (sparse, so finding one matters). They wind under the land from
  mouths on hillsides; some have a second mouth. Each mouth is a landmark, so people can see it from afar, name it
  and tell others where it is.
- **Going down:** `descend` at a mouth and `ascend` at a mouth. Below, you move only through the cave.
- **The dark:** you see 1 cell without light and 3 with a torch (wood and fiber, which people figure out after
  their first time down). A torch burns out every 12 turns below.
- **Below:** you only see the people down there with you; animals and the weather can't reach you. A cave is
  shelter: no freezing, no winter-night bite.
- **What's down there:** stone, and tin, ochre and crystal that the surface doesn't have; still pools with blind
  fish; and wonders seen only below (crystal caverns, glowworm grottos, great chambers).
- **Painting:** with ochre, `paint` leaves a few words on the wall that stay; people who come later find them.
- **Rule minds:** they go down when fed and rested, make torches first if they can, mine, sometimes paint, and
  always head back to a mouth when hungry, tired or after 30 turns. They shelter in a cave on cold nights if one is
  close.
- **Planners:** they get a `descend` step and go by habit while below.
- **The 3D view:** cave mouths are dark openings. **C** shows the cave view: the tunnels, and the people in them.
- **Measured** (rule bots, 160×120, 1,500 turns):
  - **Where a mouth is near a camp:** 13–22 trips down, tin and ochre mined, 5–16 torches made, paintings left and
    found 5–12 times, the crystal cavern seen. No one died underground.
  - **Where every mouth is 40+ tiles from both camps:** no one went.

## Going underground (U1-U5 of docs/realms-plan.md)

The 3D view can take you into the caves:
- **Getting in:** in walk view, step onto a cave mouth; or press **B** (or the "Go below" button) anywhere: you go
  to the nearest mouth if there's no cave under you; or follow someone who goes down. Walking out of a mouth (or B)
  brings you back up.
- **What it looks like:** tunnels built from the cave cells, under the land: rough rock walls, domed ceilings,
  rubble and columns (KayKit Dungeon pack), still pools, ore in the walls (ResourceBits nuggets), crystals that
  glow, glowworms on the ceiling of a grotto, torches at the mouths, and paintings on the wall where they were made
  (their words show up close). The surface and sky are hidden; it's dark but for your torch and the torches of
  people below with you (a pool of 6 lights goes to the nearest sources).
- **Orbit and fly views below** are a cut-away: no ceiling, see-through walls, so you see a whole cave system with
  its people.
- **Shift+C** flies to the nearest cave mouth; **C** still shows where the tunnels run from above.

## Arcana: magic with hard rules (A1-A8)

`gen --arcana` (`civsim/world/arcana.py`): seven lodes, each one power while it burns.

| lode | power | while it burns |
|---|---|---|
| tin | keen | see further; below, see as by torchlight |
| copper (ore) | hush | animals don't attack you |
| iron | heft | carry 4 more per level; monument work counts double |
| silver | mending | heal, and heal someone next to you |
| gold | far-speaking | talk to anyone of your band, however far |
| moonstone | far sight | see much further |
| ember | kindling | warm in any cold |

- **Talent:** about 15% of people have one lode, 1.5% all seven; fixed by the seed and the person (not
  `world.rng`); a child has a 50% chance of a parent's lode; a people (R2) leans to one lode.
- **Reserve:** `attune` takes a unit you carry in (3 points, at most 9); `burn` turns a power on or off; it costs a
  point every 4 turns (slower with mastery, half on a leyline, free at a node). Mastery grows at 20/60/150 turns.
- **Places of power:** standing stones, peaks, hot springs, crystal caverns, waterfalls, glaciers, grottos (and
  temples and mage towers); leylines join each to its nearest two (**L** in the 3D view).
- **Rituals:** three people with a talent at a node: **ward** (animals don't attack within 6 tiles for 400 turns)
  or **bless** (the land around springs back to full).
- **Heirlooms:** a master binds 2 of a lode into a design item: whoever carries it has the power. At most 6 per
  world; every holder is remembered; carrying one grips you (felt as worry at 60/200/500 turns).
- **Minds:** rule bots burn for a reason (dark, danger, hurt, heavy work, cold, exploring), attune when their
  reserve is low, look for their lode, answer rituals; planners get `attune`, `burn`, `ritual`, `enchant`; choice
  backends get options. Masters are drawn as KayKit mages; burning people have a ring of light in their lode's
  colour.

## Great works and towns (G1-G6)

Geo worlds:
- **New works** (each discovered from experience): windmill and watermill (more from farms), mine (beside hills),
  tavern (rest heals; a performance reaches 4 tiles), temple (a place of power), stables (raise a horse: ride 2
  tiles a turn over open ground), shipyard (boats over the open sea), workshop (stronger designs).
- **Towns grow:** hamlet → village (10 buildings) → town (20, with a hall, tavern or temple) → city (35, with a wall,
  castle or citadel). A walled settlement keeps animals out of its ring and gets a curtain wall with gates on roads.
- **Grand blueprints:** lighthouse (by the sea), mage tower (by a place of power; is one), citadel (a city's).
- **Seen in 3D:** building stages as sites go up, ruins where buildings burned, carts, haybales, boats, horses and
  band flags.

## The realms (R1-R5)

`worlds/realms.json` (1024×768, 8 peoples of 9, everything on):

```bash
python -m civsim.world.gen -o worlds/realms.json --seed 21 --width 1024 --height 768 --founders 9 --bands 8 \
    --geo --fire --build --magic --create --no-hunger --dormant --animal-scale 0.25 --active-margin 0 --arcana --peoples
python -m civsim.sim.server --data runs/realms --world worlds/realms.json --backend planner \
    --local-model qwen2.5:7b-instruct --small-model qwen2.5:3b-instruct --protagonists 10 --workers 4 --tick 15
```

- **Peoples** (`--peoples`): each band is shaped by the land round its camp: forest folk, hill folk, river folk,
  mountain delvers, coast folk, steppe riders, with a name, a character (in the planner's prompt), starting know-how,
  a value lean and a lode.
- **An older age:** ruins (halls, towers, barrows, stone rings) with a line of lore each, joined by old roads.
- **Journeys:** a founded settlement becomes a landmark; word reaches the nearest peoples; curious people travel there.
- **Lighter live frames:** layers that rarely change, and each mind, are sent only when they change; the viewers
  carry them forward. Loading the realms takes about 45 s.

## Run size (T8)

- **Gzipped logs:** a `--log` path ending in `.gz` is written gzipped. Replays, `mindstats` and everything else
  that reads logs open either kind.
  - **Measured:** a 1,500-turn realm run with `--light-log 10` is 34 MB plain and **4.0 MB** gzipped.
- **Pruning:** `python -m civsim.sim.log prune runs` lists what it would do: gzip logs untouched for a day, and keep
  the newest 3 checkpoints in each live data directory. Add `--apply` to do it. Nothing else is deleted.

## Live worlds (milestone 13)

Run a world continuously and watch it in a browser:

```bash
python -m civsim.sim.server --data runs/valley --backend planner --local-model qwen2.5:7b-instruct --tick 2
python -m civsim.sim.server --data runs/valley --resume          # continue after a stop or a crash
python -m civsim.sim.server --data runs/evo --world runs/evo.json --tick 0.1
```

Open http://127.0.0.1:8765. In the viewer:
- **Pause/Resume** stops and starts the world itself.
- The **speed** button sets seconds per turn.
- The slider and arrow keys browse recent turns; End catches up to the present.
- Person cards show each planner's current plan, step and thought.

- **Clock**: a turn happens every `--tick` seconds (0 = as fast as possible). The world is still turn-based underneath, so rule-bot runs stay reproducible from a seed.
  - **`--tick auto` (S3):** the next turn starts as soon as every plan asked for has come back, at least 1 s and at most 15 s after the last (`auto:N` sets the longest wait).
  - **The speed button** cycles through auto as well, showing how long the last turn took.
- **Background thinking**: planner minds send their model requests to a queue (`civsim/sim/scheduler.py`, S3) that runs `--workers` at a time (default 4; match `OLLAMA_NUM_PARALLEL`). The most urgent request goes next:
  1. first plans, replies to being spoken to, gifts, attacks, trades, hunger and failed steps;
  2. routine replans;
  3. nightly reflections;
  4. life-story chapters.

  So reflections fill the gaps between plans instead of stalling everyone at dawn.
  - People keep following their current plan while the model thinks. With no plan yet, they act by habit (the rule bot).
  - A reply that arrives within a quarter of a tick is used at once.
  - `GET /status` reports the queue: requests queued, running and done per priority, with mean and longest waits.
  - Choice backends (`local`, `decisions`) still ask every turn and stretch the tick to fit.
- **Offline runs in parallel (S3):** `python -m civsim.sim.runner ... --workers 4` lets everyone decide at the same time, so model minds wait for their replies together rather than one after another.
  - The turns are the same as with one worker: tested with rule bots and the fake planner.
  - Only which reply comes back first differs, and nothing depends on that.
- **Checkpoints** (`civsim/sim/checkpoint.py`):
  - Every `--checkpoint-every` turns, and on Ctrl-C or SIGTERM.
  - Each is a gzipped pickle of the world and every mind, written atomically.
  - Model clients are saved as references and reconnected on resume, so no API key reaches the disk. Model flags passed with `--resume` override the saved ones.
  - The newest `--keep` checkpoints are kept, plus one per 10,000 turns.
  - A resumed rule-bot run ends in exactly the same state as an uninterrupted one (tested).
  - Pickles are tied to the code version, and you should only load checkpoints you made yourself.
- **Log**: `run.jsonl` in the data directory. Events are written every turn; minds and world state every `--log-full-every` turns. On resume, lines written after the checkpoint are dropped, so turns never repeat. `python -m civsim.sim.replay runs/valley/run.jsonl` builds a replay from it.
- **Endpoints**: `GET /init`, `GET /stream` (server-sent events), `GET /status`, `POST /control` with `{"paused": bool}`, `{"tick_seconds": n or "auto"}` or `{"checkpoint": true}`. Only the standard library is used.
- **History**: the viewer's "whole run" chart shows people and know-how since turn 0, with total births, deaths and trades. It's kept at a resolution that halves as the run grows (2,000 points at most) and saved in checkpoints, so months of history stay small.
- **As a background service** (restarted after crashes and reboots; macOS LaunchAgent or Linux systemd user unit):
  ```bash
  python -m civsim.sim.service install --data runs/valley -- --backend planner --local-model qwen2.5:7b-instruct --tick 5
  python -m civsim.sim.service uninstall --data runs/valley      # the run itself is kept
  ```
  `show` prints the file instead of installing it. The service runs the server with `--auto`: resume if `--data` holds a run, otherwise start one. Output goes to `<data>/server.log`.
- **Safety**: the server listens on 127.0.0.1 by default. On any other `--host`, `/control` needs a token: pass `--token`, or one is generated and printed. Open the viewer with `?token=...` to use the controls.

## What's next

See [ROADMAP.md](ROADMAP.md) for milestones M8–M14. Earlier ideas:

The six-step build order from the context doc is done. Natural next steps:
- **Live LLM runs**: compare the Decisions backend against the rule bot on real Gemini output and tune the prompt and sampling from what the viewer shows.
- **Sleep rewriting with a text model**: condense each night's memories into first-person lines, as Pino does.
- **A bigger world**: more people, a larger map, seasons or scarcity to create pressure and conflict.
- **A live viewer**: stream turns over a WebSocket to the same page instead of replaying a log.

## Strongholds of an older age

`gen --strongholds` (geo worlds) stands old castles, keeps (a tower in a ring of walls), watchtowers and dungeons on
open ground from the first turn: one within 8-22 tiles of each camp, more across the land (32 on the realms). Each
is a landmark with a line of lore, and its buildings work like the monuments they are: a castle shelters, keeps
animals off and sees far; a tower sees far. They never fall to ruin.

- `claim`: standing at one, take it for your people. Another people's stronghold can be seized only when none of
  them is within 4 tiles, and seizing sours the ties between the two peoples (-8). A held stronghold none of its
  people comes near for 20 days stands empty again.
- `delve`: a dungeon is a chain of 3-6 rooms (guardroom, crypt, armoury, a collapsed hall that takes three
  delves...). A cleared room gives what lies there; some hold carvings that teach a recipe; the vault holds gold,
  silver and, with magic, a hoard (an heirloom).
- Minds: rule bots set out for a stronghold they know of (to claim it, or, if ambitious, to seize one; or to
  search a dungeon); planners get `claim` and `delve` steps and a line listing the strongholds they know.
- Chronicle: claims, seizures, abandonment, the deepest room reached, hoards and lost crafts found.
- 3D: an unheld stronghold is grey and weathered with rubble round it and no flags; a held one takes its people's
  colours, flags and banners. A dungeon is a pillared stair (Dungeon Pack); its torches go out once it is searched.

## Watching, listening and playing (night of 16-17 Nov; docs/night-log.md)

- **Sound** (the Sound button, or N): wind, rain, birdsong, crickets and surf from five CC0 loops; river, fire, cave
  air and every spot sound synthesised (axe, pick, spade and hammer near people at work; a horn, bell, chime or tune
  when something happens). Replays synthesise all of it.
- **Director** (T): the camera goes where things happen and circles them. A **news ticker** shows the chronicle's
  lines as they happen (`/news`); click one to go there.
- **Morning digest:** `/digest?hours=12&format=text` covers what happened while you were away: numbers, health, the
  chronicle's passages and every line it noted.
- **Settings** (live): quality, resolution cap, sound and volume, director, ticker, name tags, speech bubbles.
- **Tuning** (backquote, live): look knobs saved per viewer; `?inspect` adds GPU ms per frame, "measure each part",
  and the three.js Inspector.
- **Walk view collides** with buildings, castle walls (the gate stays open) and trees, through Rapier (loaded only
  when you walk, live).
- **Dungeon interiors** (I near a dungeon): its rooms below, furnished by kind and lit as they're searched.
- **Build mode** (while playing someone; the Build section of the play panel): a ghost piece snaps to the slot under
  the pointer, green where it would hold. A click shapes the part and places it.
- **Debris** flies when a building near you burns, falls to ruin or collapses. **Graves** mark where people died (in
  worlds with societies), saplings grow back in cut woods, and people face each other when they talk.
- **Minds:**
  - P5: a character of six numbers drifts with experience.
  - P6: talk can carry a value, which those who trust the speaker take up; children start with a softened copy of
    their parents' values.
  - M32: rule minds build huts, stores and workshops piece by piece near home; planners use `build_from`.
- **Strongholds as seats:** a people's held castle or keep is its home, and standing comes with holding it.
- **Boars and rabbits** are Gobkit models (CC0).

## Credits and licences

- civsim's own code and data: MIT (`LICENSE`).
- 3D models: [KayKit](https://kaylousberg.com) by Kay Lousberg (Medieval Hexagon, Resource Bits, Dungeon, Forest
  Nature, Adventurers, Character Animations; licence files in `viewer/assets/`), [Quaternius](https://quaternius.com)
  (animals, Medieval Village MegaKit) and Gobkit (boars, rabbits), all CC0.
- Ground textures and sky: [Poly Haven](https://polyhaven.com), CC0 (`viewer/assets/textures/SOURCES.md`).
- Ambient sounds: SFXMint, CC0 (`viewer/assets/sounds/SOURCES.md`).
- Vendored libraries: [three.js](https://threejs.org) (MIT), [Rapier](https://rapier.rs) (Apache 2.0),
  [Tweakpane](https://tweakpane.github.io/docs/) (MIT); licences in `viewer/vendor/`.
