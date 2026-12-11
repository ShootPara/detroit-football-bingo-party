# Scheduling and publishing

The generator takes a reviewed local schedule file. Use a source you have permission to use and verify each kickoff and schedule change. Keep the runtime config, the publisher credential, and the runtime directory outside a public checkout.

## Schedule maintenance

Review fixtures when the season schedule is released, when a kickoff can move, and before the next due time. Record changes by replacing the local schedule file in one operation. Keep the private key and public ID stable if a date moves. Record confirmed finals to move packs into history sooner. Mark cancellations and postponements when confirmed. Add postseason games after the matchup and kickoff are confirmed, including the final game the featured city plays. Save new season schedules as they become available.

The due time is kickoff UTC minus 47 hours. The page shows the confirmed kickoff and counts down to that same due time until a pack is ready. The pack manifest retains its usual published-pack structure. The reconciler catches up after a missed run if kickoff is still ahead. A newly premature pack is withdrawn until its revised due time. A published pack can move into history as soon as its game is marked complete. If the status is still scheduled or in progress after kickoff, the pack remains available and moves into history automatically when the next game's publication window opens. The next drop proceeds independently, and its page can show it as pending while the past pack remains downloadable. The public history keeps the newest configured number of past packs.

## Run on Windows

Test using the offline example first. Create a production copy of the configuration with paths for the private schedule and runtime state. Confirm that the intended task account can read these paths and run the exact Python interpreter. Register the jobs from an elevated PowerShell window. The tasks themselves run with limited rights.

```powershell
.\scripts\Install-BingoTask.ps1 -ConfigPath C:\BingoRuntime\config.toml -Python "C:\Bingo\.venv\Scripts\python.exe"
```

Use the actual interpreter path as one quoted argument. The reconciliation task starts at boot and repeats every five minutes. It arms a separate one-shot trigger for the next eligible window. The installer grants the limited task account access to update that due task. Inspect the due task's UTC StartBoundary and the recent task result. The wrapper sends diagnostics to reconcile.log next to the configured TOML file. Leave the machine clock synchronized.

Use reconcile on its own for an immediate local run. Use reconcile --rebuild after intentional template or art changes. Time overrides are available with offline fixture configs.

## Serve a release

Every release directory contains the complete public file set. The private active.json receipt identifies the latest acknowledged directory. Serve that exact directory at the configured URL prefix. Do a single release switch after the site and every file have staged successfully. Point requests only at the active snapshot, return 404 for retired paths, and set revalidation or no-store cache headers on the manifest and pack URLs. Apply equivalent cache rules at any edge host.

An optional publisher adapter can accept an authenticated upload and switch the release atomically. In that case set publish.url to the HTTPS route ending in /bingo/_publish and publish.token_file to the path of a private token file. The adapter receives a base revision, a new content hash, and base64-encoded relative file paths. The revision is SHA-256 over the UTF-8 file list sorted by path, with one path:sha256 line per file including the newline. A publisher must compare the base revision, commit only a complete staged release, and verify the public time window. Anonymous responses serve the ready file bytes.

After upload, the generator verifies every live file by hash and tests that retired URLs return 404 or 410. If a connection drops after committing, the pending receipt allows readback to confirm the result. A conflicting remote revision requires operator review before another release is written. Preserve the private state directory when upgrading or restoring the scheduler.

Runtime costs depend on the static host and the configured free-tier data sources. Visitors read static files. The checked-in fixture is synthetic and runs offline.

## Matchup lines

For live generation, replace the example's markets.line_fixture setting with markets.desktop_source pointing to the original desktop nfl_bingo package. Configure SportsGameOdds and PropLine credentials in the desktop vault or its local configuration. The generator checks both teams and the kickoff, tries SportsGameOdds first, and adds PropLine lines if the primary pool cannot build a complete pack. The second source augments the first for the same game.

Each named player, city team or combined statistic contributes at most one family. A drive goal requires a line for longest drive yards or longest drive plays. Game-wide drive maxima apply to either team. Current feeds may omit drive markets entirely. The generator prefers a genuine alternate and prints its exact winning count. When a family has only main lines, it can lower an observed over to 70% of its winning count, rounded down to a playable step. For example, over 5.5 catches can become four catches. Quoted targets use the observed price for tiering. Derived targets receive editorial tiers and retain the original line and its price as private evidence. A quoted first-half under can appear as a limit marked at halftime. All other squares are marked when reached.

The public JSON and PDF contain just the goals and tiers. Keep credentials, the normalized candidate record and provider responses in private state. Sparse coverage leaves the pack pending. The live generator can retry during the pre-kickoff window at six-hour intervals.

For offline work, set markets.line_fixture to a JSON file following data/fixtures/matchup-lines.json. Each snapshot matches the private game key, both city labels and kickoff. Each line specifies scope in its family prefix (player, team or game), participant name, statistic, period, side, observed threshold, American odds and is_main. The sparse example in data/fixtures/28-families.json exercises the pending state. Both the build-json and reconcile commands use the same conversion and card validation.

## Recovery and drop verification

Each provider has its own private attempt record in state/market-attempts. Read the provider's outcome, attemptedAt, nextRetryUtc, selection and calls. A failed refresh can use normalized lines saved atomically under state/market-snapshots. The private game key, both cities and exact UTC kickoff must match. The default maximum snapshot age is 12 hours. Set markets.snapshot_hours to an integer from 1 to 47 to change it.

The six-hour retry interval survives restarts. A longer HTTP Retry-After delay takes precedence. Each outgoing request reserves one call on disk, with ceilings of eight primary and 32 secondary requests per game, including after a reschedule. A spent budget or kickoff ends new requests. A transport or quota error from one provider still permits the other to supply lines. Sparse markets keep the pack pending. Rendering failures appear as render_failure in reconcile.log. Reconciliation retries the render from the saved cards.

To rehearse under the actual Windows task identity, create an empty rehearse.request next to the private TOML and start the reconciliation task. Look for a fresh rehearsal.json in that directory and a successful task result. The rehearsal renders two synthetic game packs in temporary storage. It interrupts the second acknowledgement and checks readback, single publication of each game, and preservation of the archive. It also checks credential readability and verifies the live release by authenticated revision and public file hashes without fetching provider markets.

On a real drop, the renderer checks the ten-page Letter PDF against the JSON, and the publisher reads back every public file by hash before acknowledging the release. Inspect the current locator, its JSON and PDF, the active receipt, and the task result to confirm delivery.
