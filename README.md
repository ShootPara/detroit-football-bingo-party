# Detroit Football Bingo Party

Print one card per guest and watch the game together. Mark a square when its event is established or its running total is reached. Mark an “at halftime” limit only when the first half ends. Ignore plays overturned on review. The center is FREE. For entertainment only.

The generator creates one pack of ten distinct Letter-size cards per confirmed matchup. Trifecta runs it 47 elapsed hours before kickoff. The public page shows the confirmed kickoff and counts down to the card drop. It serves prebuilt HTML, JSON, and PDFs. Each new pack uses lines from the confirmed matchup for named players, city teams and combined totals. A drive square requires a line measuring that drive statistic. The offline example uses a synthetic schedule and matching synthetic lines and runs without credentials.

[Public edition](https://slopcopy.com/bingo/)

## Build an offline pack

Use Python 3.12. The dependency versions are pinned in requirements.txt. The commands below use PowerShell on Windows. On macOS or Linux, use python3.12 for creating the environment and .venv/bin/python for the remaining commands. A system Cairo library may be needed if your operating system builds PyCairo from source.

```powershell
git clone https://github.com/ShootPara/detroit-football-bingo-party.git
cd detroit-football-bingo-party
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -B -m bingo --config config.example.toml build-json --id 2030-09-08-game --now 2030-09-06T18:01:00Z --out .state/demo-pack.json
.\.venv\Scripts\python.exe -B -m bingo --config config.example.toml reconcile --now 2030-09-06T18:01:00Z
```

The fixture time is during the test game's publication window. The reconciliation command prints the directory containing the entire static release. To view it locally, mount that directory as /bingo/ under any static HTTP server. Open /bingo/ and select the PDF download. Print at Actual size (100%).

## Customize a copy

1. Copy config.example.toml and the schedule and matchup-line fixtures in data/fixtures/ to your own working files. Point the config at your files and private runtime state. Set the featured city, allowed city labels, timezone, completed-pack count, and your repository URL.
2. Give each confirmed game a stable private key and an unrelated public ID. Use an opaque g- identifier followed by twelve lowercase hex characters, or a neutral YYYY-MM-DD-game identifier that stays unchanged if kickoff moves. Supply an offset-qualified ISO timestamp for kickoffUtc. Stages are preseason, regular, and postseason. Status values are scheduled, in_progress, completed, postponed, canceled, and tbd. Use null for a TBD date. Include only the featured city's games.
3. Configure tier weights in the TOML and supported statistics in bingo/market.py. Supply at least 29 distinct eligible participant/statistic families. Each card needs 24 families, at least 16 easy squares, at least eight plausible first-half marks and at most two stretch squares. Each pair shares at most 20 families. A sparse matchup stays pending. The fixture format binds each set of lines to the schedule's game key, cities and UTC kickoff.
4. Set a title ending in “Bingo Party,” an art description, a palette, and a local RGB PNG in the style section. Rebuild and inspect the cards at full size before publishing. Follow the included notices for the fonts. Use art you have permission to redistribute.
5. Configure the scheduler on the generation machine and point the host at the latest complete release directory. Review the [operations guide](OPERATIONS.md) for due-time handling, updates, and retirement.

## JSON

Under the site prefix, api/v1/index.json contains schemaVersion, current, and history. Each pack locator contains an id, city matchup, UTC kickoff, and its JSON and PDF URLs. The current locator is null between publishable games.

Each game JSON contains schemaVersion, id, matchup, kickoffUtc, generatedAtUtc, mode, and ten cards. Each card supplies an id and 25 row-major cells of id, text, and tier. Cell 12 is FREE. Tier names are easy, medium, stretch, and free.

To make a private interactive mini-app, read a game JSON from your own static folder and draw five columns from the stored cells. Use the card ID to choose a board and store marked cell IDs in localStorage. Resolve marks from play as it happens. Keep the printable download available for guests who prefer paper.

## Artwork and fonts

The football diamond and illustrated Detroit riverfront are original project artwork. The print renderer embeds one lossless original art image for the entire pack. The smaller web derivative uses lossless WebP. The original image and vector are included under the project license.

Anton and Source Sans 3 are distributed under the SIL Open Font License. Their license files are in site/fonts/.

- [Anton source](https://github.com/google/fonts/tree/cee74d7ca45d66d5c1878c828645c862f2788d2d/ofl/anton)
- [Source Sans 3 source](https://github.com/adobe-fonts/source-sans/tree/87b37a2daaed80fcb8e8ccb0085c4d72ddade12e/TTF)
