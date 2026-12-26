# wh

willhaben.at from the terminal. It reads the public pages (and, with `wh login`, your chats and own ads), 4 requests at a time (at most 4 per second), and keeps every ad it sees in a local SQLite database. Claude does the judging on top of that.

```
wh search dji fpv goggles v2            # list ads (junk filtered), --md for a note, --json for scripts
wh search --url computer-tablets/notebooks-5831 --max 800 --profile laptop --area wien,noe
wh facets rtx --url computer-tablets-5828   # willhaben's subcategories and filters for a search, with counts
wh ad 1041160074                        # one ad in full, with seller info and price history
wh history 1041160074                   # each price it had, from when to when wh saw it (database only, no request; --json)
wh photos 1041160074 ./photos           # photos as JPEG (WebP gets converted with magick)
wh status                               # online? price? for every open Marketplace note with an `ad:`
wh sweep                                # run the `search:` of every open buy/wanted note, write the results in
wh sweep --json --no-write              # the same as JSON for a script or a timer, notes left alone
wh profiles                             # built-in profiles and templates a note's `wh-profile` can name
wh doctor                               # check config, notes, skill install, templates, database and tools

wh find 2x16gb ddr4 3200 --area wien,noe   # the best deals: ads below their market value, best first
wh find tv 45-55 zoll                   # works for whole kinds too (sizes for tv/monitor)
wh value "LG OLED55C1"                  # what an item (or an ad link) is worth used, and the ads behind it
wh value dell u2723qe                   # a bare model gets its kind from the ads already in the database
wh crawl --list                         # the categories behind the market values, and when they were last read
wh watch add gpu --kind gpu --below 0.35   # a saved find; `wh watch run --json` reports new deals once (for a timer)

wh cars --type coupe --max 7000 --ps-max 199 --hours 3   # used cars, ranked against cars of the same engine, age and km
wh cars <link> <link>                   # one table of what decides a car, its value and the cars behind it

wh offer <link>                         # a haggling plan in round prices: first offer, counter steps, last offer, odds
wh offer <link> --offered 80 --counter 110   # after the seller answered: the next step and its reply draft
wh offer --backtest tv speakers         # what happened to ads between two full crawls: gone, early, cut

wh deal <link> --for "a friend"         # AI: worth buying (for whom)? verdict, comparables, offer, questions
wh advise                               # AI: should my live ads get a lower price? (one Claude call per ad, in parallel)
wh hunt Laptop                          # AI: sweep a buy note, Claude writes the best picks into it
```

The AI commands gather the data and ask `claude -p` (no tools, so it only reasons over what wh gives it) with the rules from the `willhaben` skill (`skill/willhaben/` in this repo, installed as `~/.claude/skills/willhaben`): the ground rules from `SKILL.md` plus `buying.md` for `deal` and `hunt`, or `selling.md` for `advise`. An old single-file `SKILL.md` still works (wh takes the matching sections from it), and without an installed skill wh uses the copy in this repo. `--no-ai` prints the data and the task instead, which is what Claude itself uses inside a session.

## Your login: chats and own ads

```
wh login                                # take the willhaben login from your browser (log in at willhaben.at there first)
wh chats --waiting                      # chats where the other side wrote last
wh chat a2b3c4d5                        # one chat's messages
wh send a2b3c4d5 "Ja, ist noch da."     # shows the message and asks before sending
wh myads                                # your ads with views and watchers
wh edit 1041160074 --price 170          # shows the change and asks before saving, then checks it saved
wh tui                                  # all of it full-screen: chats, replies, your ads and prices (keys at the bottom)
```

You log in at willhaben.at in your own browser; wh never sees your password. `wh login` takes the session cookie from Firefox (re-read on every run), Chrome, Chromium, Brave, Edge, Vivaldi or Arc (Linux and macOS; on a Mac the Keychain asks once), from an [rbw](https://github.com/doy/rbw) entry (`--rbw ENTRY`), or pasted (`--paste`, which shows where to copy it in each browser, Safari included). The session lasts about 5 days; when it expires wh says so, and you log in again in the browser. `wh doctor` says where the login comes from. Windows browsers are not supported (paste works).

willhaben's terms don't allow automated access, so this could get your account limited. wh only does what you ask, one request at a time with a pause, and never sends or saves without a yes.

## Market values

`find`, `value` and `watch` know 18 kinds of items: ram, gpu, cpu, mainboard, psu, disk, monitor, tv, laptop, pc, server, phone, tablet, console, headphones, speakers, hifi and turntable (`market.py`). Each kind reads its willhaben categories whole (`wh crawl`: about 180k ads in 4 minutes at the rate limit, then only the new ads; `find` and `value` crawl what they need by themselves, a full crawl at most once every 20 hours) and turns every ad into specs and *keys*: `ddr4 · dimm · 2x16 · 3200`, then `ddr4 · dimm · 2x16`, then `ddr4 · dimm · 32 GB`.

- **Market value** = the weighted median asking price of ads with the same key over the last 90 days, at the most specific key with enough sellers. One vote per seller (dealers repost), outliers (below a third or above three times the median) dropped, ads that sat unsold for weeks or are gone count a bit less, dealers' new stock and defects not at all. The confidence (high/medium/low) comes from the number of sellers and how far apart their prices are.
- **A deal** is an ad below that value. `find` shows the best first and checks the top ads in full (still online? does the description match? seller's account age, photos). Ads more than 55 % below value are listed separately unless the seller gives a reason ("Notverkauf", "muss weg", Umzug …): they're as often parts, defects or scams as they're bargains, so read them, but they're never hidden.
- **Anything else** (`wh find sony a7 iii`): a keyword search, then Claude (`claude -p`, model `WH_LABEL_MODEL`, default haiku, 60 ads per call, 4 at a time) names the product in each ad and says which ones are what you asked for; their prices give the value. `--no-ai` counts every ad whose title has all the words instead (low confidence). The product names are stored per ad.
- `wh deal` adds the ad's market value to what Claude sees when wh knows its kind and has crawled the category.
- Ads nobody has seen for 180 days are forgotten after each full crawl (except the ones a note's sweep found).
- Ads without a clear key (no model, size or capacity in the text) get no value instead of a wrong one. Accessories and parts in the categories (controllers, cases, TV power boards …) are recognised and left out.
- **Watches** (`~/.config/wh/watches.toml`, edited with `wh watch add/rm`): `wh watch run` reports matching ads that are new or cheaper since the watch's last run and at least `below` (default 25 %) under value, each once. The ads of a category's first full crawl are the starting stock, not news. `--json` is made for a timer or an agent. `--budget SECONDS` stops starting new watches after that long (least recently run first; the JSON lists the `skipped` ones), so a timer with a hard time limit still gets partial results. Watch runs are CPU-bound on a big database (100k+ ads): the market index is built once per kind and run. `wh crawl --new --budget SECONDS` likewise starts no further page after that long and keeps what it read.
- Asking prices aren't selling prices, and the value is only as good as the key: check the comparables (`wh value <ad link>` lists them).

## Used cars (wh cars)

- The value comes from cars of the same make, model, fuel, body type and power, within 4 years and 80,000 km; with too few of those it takes a similar engine (up to 30 % more or less power), then any body type. Their asking prices are moved to the car's year and mileage with the price drop measured in the same search, then a weighted median. Fewer than 3 such cars: no value, and the ad is listed on its own instead of being dropped. Few or scattered prices, or only older or only newer cars, mean low confidence, and those cars come after the others. By link the price drop is measured on fewer ads, so a value can differ a little from the list.
- Checked on 2026-12-26 by valuing about 4,300 real ads from the others: half of them were within 10 % of their value for common cars from 2013 on, and within 16 % for coupés and cabrios of any age. Cheap old cars are harder: for coupés and cabrios asking 1,500 to 7,000 euros half were off by more than 24 % and a quarter by more than 47 %. Cheap ads also look about 15 % below value simply because they were picked for being cheap, so compare a gap with the "middle car" line under the table.
- Cars whose seller neither ticked the Pickerl box nor clearly says in the title that it has one, damaged ones and export sales are left out and counted (`--all` keeps them). The table also shows first registration, km, PS, Pickerl, owners, accident and service book (`?` when the ad doesn't say), private or dealer, engine tax per year, and quotes what the ad says about defects, accidents, rust, belt or chain. All of that is the seller's word.
- `--hours` asks the public OSRM server for driving times. It gets only the rough middle of each postcode area, taken from ads in the local database, and `--from` (default 1010); times are stored, so a place is asked once. They're without traffic.
- Car ads aren't stored in the `ads` table, so the other market values and the crawl don't see them.
- willhaben is the only source. AutoScout24.at was looked at and left out: its terms (§ 8.2, read on 2026-12-26) allow searching only through the forms on the site and forbid automated queries by script, § 8.3 forbids building a database from it, and its robots.txt closes the search results.

## Price room (wh offer)

`wh offer <ad>` makes a plan to haggle, without AI. It starts from a rule of thumb (private sellers usually come down 10–25 %, dealers 0–5 %) and shifts it by the ad's signals, each labelled as coming from the ad, from measurements in the database, or from a rule of thumb:

- **Time online:** the earliest of willhaben's online-since date and wh's first sighting (bumps reset willhaben's date), and the days until a private ad expires (45 days after publishing).
- **Price cuts:** the ad's own history plus willhaben's record of the last cut (old price and date), which wh stores from the search pages.
- **The text:** VB, Fixpreis or "nicht verhandelbar", a stale "300 Fix" above the current price, muss weg or Umzug, pickup only.
- **The seller:** private or dealer, how many ads they have online (15–40 is a clear-out; more is a trader in practice), a brand-new account, and how often they cut the price on their other ads wh has seen.
- **The market:** the ask against the market value when wh knows the kind (a loose match, such as a TV valued by brand and size only, counts as rough), otherwise a keyword search for similar ads; and what comparable ads did between the first and the last full crawl of their category.

The result is a plan: a first offer that about one seller in four takes (never below 65 % of the ask, so with a wide band it can be more), one or two counter steps, and the last offer at the lowest price the seller will probably still accept (about even odds), which is also the walk-away price. Concede one step at a time, only after a no; take a counter at or below your next step. Ads already below a trusted market value get a gentler plan that ends at the ask; ads whose likely floor is above the value get "walk away". wh also shows the odds of a deal at all and what one costs on average, the reasons, and a short German reply with the first offer for after the seller answered your first questions (`name`, `location` and an optional `message` template in the config). After the seller answered, `--offered EUR` (your last offer) and `--counter EUR` (their price, if they named one) give the next step and its reply. `wh deal` gets the same plan.

Every price is a round amount, because odd amounts are awkward to pay in cash at a pickup: whole euros under €20, multiples of €5 up to €200 and of €10 above. The odds are computed for the rounded prices. On small ads the €5 steps leave little room: a €45 ad gets €35 and €40.

Harder haggling costs deals. Over the backtest's 99k private ads (each estimated as of the first crawl), the old offer sat at a median 90 % of the ask and the old walk-away at 92 %; the new plan opens at 73 % and stops at 83 %. Under the old 5–15 % band that cuts the odds of a deal at all from about two in three to one in three; under the new 10–25 % band it stays near three in five. The band was widened after a handful of real negotiations ended lower than the old one said, often on the first offer, so the truth is probably in between. Of the ads that cut their price between two crawls, 43 % went down to the new last offer (66 % to the old walk-away): a lower bound, since nobody sees what sellers take in a chat.

**How strong the evidence is:** nobody ever sees the price a used item finally sells for, so the odds are a guess. The band is read as "four in five sellers take the high end, one in five go down to the low end". What is measured is what asking prices did: `wh offer --backtest [kinds]` takes every ad online at a category's first complete crawl and checks it at the last one (at least two days later). Over 14 days of nightly crawls (November 2026, 93k private ads in 10 kinds), 36 % were gone, 13 % went before their end date (sold or taken down), and 11 % had cut their price (median −11 %, a quarter by 20 % or more). Ads at or below the market value went early about twice as often as ads above 130 % of it; ads 90–130 % of value were cut most often. Ads saying VB cut a bit more often (about 15 %); ads saying Fixpreis went early more often and still cut as often as the rest, by a median of about 9 %. Dealers cut rarely and by 3–6 %. Treat the numbers as direction, not precision.

## Install

One command on macOS or Linux; run it again to update. It also updates an older install: local edits are kept aside (git stash, a backup branch), and an old download without git is moved to `wh.old-<date>`.

```bash
curl -fsSL https://raw.githubusercontent.com/Qantrex/wh/main/install.sh | bash
```

It clones the repo to `~/Projects/wh` (`WH_DIR` changes that), links `wh` into `~/.local/bin` and the skill into `~/.claude/skills/willhaben`, puts `~/.local/bin` on your PATH, gets Python 3.11+ if needed (Homebrew, or on a Mac without it python.org's installer, then run it again), and asks for your name, place and notes folder once (`~/.config/wh/config.toml`).

By hand: needs Python 3.11+ (standard library only) and, for the AI commands, Claude Code. Both links point into the clone, so a `git pull` updates the tool and the skill at once.

```bash
git clone https://github.com/Qantrex/wh ~/Projects/wh && cd ~/Projects/wh
mkdir -p ~/.local/bin ~/.claude/skills ~/.config/wh/templates
ln -sf "$PWD/wh" ~/.local/bin/wh                      # ~/.local/bin must be on your PATH
[ -d ~/.claude/skills/willhaben ] && [ ! -L ~/.claude/skills/willhaben ] &&
  mv ~/.claude/skills/willhaben ~/.claude/skills/willhaben.old   # an old copied skill: keep it aside
ln -sfn "$PWD/skill/willhaben" ~/.claude/skills/willhaben
[ -f ~/.config/wh/config.toml ] || printf 'notes = "~/path/to/marketplace-notes"\n' > ~/.config/wh/config.toml
wh doctor                                             # checks all of the above, sends no request
python3 test_wh.py                                    # offline tests
```

The database (`~/.local/share/wh/wh.db`) starts empty and builds up the price history as you search.

## Speed

A full `wh sweep` of the five buy notes (28 searches, 41 pages) takes about 12 s; one request every 1.1 s took 46 s. The time is almost all network: parsing a 200-ad page takes ~14 ms, the profiles ~0.25 ms per ad, storing 1000 ads ~6 ms (one transaction per run). Preparing a 28-note sweep on a database with 800k price rows takes under a second. `sweep` puts the searches of every note into one queue, page 1 of each search first (it says how many pages there are), then the rest.

If willhaben pushes back (HTTP 403/429/503 or a Cloudflare challenge page), every worker drops to one request per `WH_DELAY` for the rest of the run. A request that keeps failing marks its search incomplete in the note instead of stopping the run.

## Files

- `wh`: the command (Python 3.11+, standard library only). Linked as `~/.local/bin/wh`.
- `offer.py`: `wh offer`'s estimate (signals, round prices, the haggling plan with odds, next step, reply drafts), pure Python without network or database.
- `account.py`: the logged-in part (`login`, `chats`, `chat`, `send`, `myads`, `edit`): cookie import from browsers, willhaben's web API and chat WebSocket.
- `tui.py`: `wh tui`, the full-screen view of chats and own ads (curses).
- `market.py`: the kinds of items (categories, spec extractors, keys) and the market value maths, pure Python without network or database.
- `cars.py`: used cars: the facts from an ad's fields and text, market value, ranking, engine tax, pure Python without network or database.
- `profiles.py`: per-category knowledge that turns ads into comparable specs and filters junk: the built-in profiles (`laptop`, `pc`, `server`, `hue`) and the template engine. A buy note picks one with `wh-profile: laptop`.
- `templates/example.toml`: a sample template. Your own live in `~/.config/wh/templates/` (see [Templates](#templates)).
- `skill/willhaben/`: the Claude skill. `SKILL.md` (commands + ground rules) plus `buying.md`, `selling.md` and `data.md`, read when needed.
- `test_wh.py`: unit tests, no network, from any folder: `python3 test_wh.py`. GitHub Actions runs them on every push.
- `CLAUDE.md`: notes for Claude Code working on this repo.

## Templates

Most searches don't need code: a template says what's junk, which columns to show, what scores higher and what an item costs new. Built-in profiles are only for items that need real parsing (RAM and GPU tiers, pack sizes).

- One TOML file per template in `~/.config/wh/templates/` (plus any directory in `WH_TEMPLATES`, which can override one by name). The file name is the profile name: `espresso.toml` is `wh-profile: espresso`.
- `[[junk]]` rules (title and/or text pattern, optional `unless`), `[[require]]` rules, `[[field]]` columns whose values carry a `score` and optionally a `new` price (adds "new €X (−Y %)"), `[shortlist]` with `min_score` and `sort`, and `category` for the sweep's wrong-category warning. `templates/example.toml` documents every key in its header; copy it to start a new one.
- `wh profiles` lists everything and shows broken templates with the reason; a broken one is skipped and every other command says so, but keeps working. A note naming an unknown profile gets a warning and is swept without one.
- Test a template on real ads with `wh search --url '<search URL>' --profile <name> --all --json` (junk reason, fields and score per ad) or `wh sweep <note> --dry-run`.

## Notes it works with

Notes in the notes folder (`notes` in the config, `WH_NOTES` overrides), with YAML properties:

- sell notes: `type: sell`, `status: live`, `ad: <willhaben-Code>`
- buy/wanted notes: `type: buy` or `wanted`, `status: open`, `for:` (who or what it's for), `search:` (one willhaben search URL per line), optional `wh-profile` (a built-in profile or a template) and `wh-area`
- `for:` (`me`, `homelab`, `<name> (friend)` …) says who a purchase is for. `hunt` puts it at the top of what Claude sees ("judge only by this person's needs"); `sweep` and `hunt` warn when it's missing. `wh deal <ad> --for "a friend"` does the same for a single ad; without `--for`, Claude is told not to assume it's for you.
- `wh-area: wien, noe` marks the ads in those states (a "Near" column, "N in Wien/NÖ" in the sweep line, and a hint for Claude in `hunt`). It never filters anything out: a good deal further away can still be picked up or shipped.

`wh` only writes `checked`, `updated` and its own blocks between `<!-- wh:sweep -->` / `<!-- wh:picks -->` markers. It reads the note again right before each (atomic) write, so what you type while a sweep or Claude runs stays. `hunt` saves the sweep before asking Claude, so a failed Claude call doesn't lose it. Hidden folders (Obsidian's `.trash` and `.obsidian`) are never read.

A sweep's "new", "price cuts" and "gone" compare with earlier runs of the same search URL (changing a URL starts over). "Gone" compares with the last run that read every page. `--dry-run` records no run, so the next real sweep still compares with the last real one.

`wh sweep --json` prints, per note, the market line, the new ads, the price cuts (with `was`), the gone ads, the shortlist and any warnings, for a script or an agent on a timer. Progress goes to stderr, so stdout is only the JSON. `--no-write` records the run (so the next sweep's "new" starts from here) but leaves the notes alone, for a machine that only has a copy of them.

When most ads of a search fall outside the profile's willhaben category (`profiles.CATEGORY`), the sweep says so and suggests the URL inside it. Category ids count, slugs don't: `laptops-notebooks-5824` is all of "Computer / Software", the notebooks are `computer-tablets/notebooks-5831`. `wh facets` shows the subcategories of any search.

## Private data

Nothing personal belongs in this repo, and `.gitignore` blocks the usual suspects. Everything about you stays on your machine:

| What | Where |
|---|---|
| Settings (`notes`, `skill`, `location`, `name`, `message`) | `~/.config/wh/config.toml` |
| Your own rules for Claude, over the skill's defaults (e.g. payment, pickup, tone) | `~/.config/wh/rules.md` |
| Your templates | `~/.config/wh/templates/` |
| Ads, price history, old exports | `~/.local/share/wh/` |
| Your willhaben session (`wh login`, mode 600; `wh logout` deletes it) | `~/.local/share/wh/session.json` |
| Notes | your notes folder |

```toml
# ~/.config/wh/config.toml
notes = "~/path/to/marketplace-notes"
location = "1010 Wien"        # optional: lets Claude weigh pickup distance, and wh offer say pickup or PayLivery
name = "Alex"                 # optional: signs wh offer's reply draft
# message = "Hallo! {pickup} Wären {offer} ok?\nLG {name}"   # optional: your own wording for that reply
```

The AI commands (`deal`, `advise`, `hunt`) are the exception: they send what they gather to Claude, including the note, the `location`, the skill's rules and your `rules.md`. `--no-ai` prints it instead of sending it.

## Settings

| Env | Default |
|---|---|
| `WH_CONFIG` | `~/.config/wh` |
| `WH_DB` | `~/.local/share/wh/wh.db` |
| `WH_SESSION` | `~/.local/share/wh/session.json` |
| `WH_NOTES` | `notes` in the config, else `~/.local/share/wh/notes` |
| `WH_SKILL` | `skill` in the config, else `~/.claude/skills/willhaben/SKILL.md` (a file or its folder; `buying.md`/`selling.md` are read next to it) |
| `WH_TEMPLATES` | extra template directories |
| `WH_WORKERS` | `4` requests at once (`1` for one at a time) |
| `WH_RATE` | `4` requests per second, all workers together |
| `WH_DELAY` | `1.1` seconds between requests once willhaben pushes back |
| `WH_MODEL` | Claude Code's default model |
| `WH_LABEL_MODEL` | `haiku`: the model `wh find` uses to name products for items outside the kinds |

wh has no timer of its own; `wh sweep --json --no-write` is made for one (a systemd timer, cron, an agent).
