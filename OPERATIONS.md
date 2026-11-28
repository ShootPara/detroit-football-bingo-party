# Scheduling and publishing

The generator takes a reviewed local schedule file. Use a source you have permission to use and verify each kickoff and final status. Keep the runtime config, the publisher credential, and the runtime directory outside a public checkout.

## Schedule maintenance

Review fixtures when the season schedule is released, when a kickoff can move, and before the next due time. Record changes by replacing the local schedule file in one operation. Keep the private key and public ID stable if a date moves. Enter confirmed finals as completed, canceled games as canceled, and postponed games as postponed until a confirmed date is available. Add postseason games after the matchup and kickoff are confirmed, including the final game the featured city plays. Save new season schedules as they become available.

The due time is kickoff UTC minus 47 hours. The page shows the confirmed kickoff and counts down to that same due time until a pack is ready. The pack manifest retains its usual published-pack structure. The reconciler catches up after a missed run if kickoff is still ahead. A newly premature pack is withdrawn until its revised due time. A completed game can move into history if its pack was previously published. The public history keeps the newest configured number of completed packs. The current download stays available during the game until the reviewed status changes.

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

Host costs depend on the selected static platform. This project requires no odds API, database, per-visitor generation, or account system. Keep event and schedule sources private. The checked-in fixture is synthetic and safe to publish.

## Matchup-specific player cards

For a private market-backed build, set markets.desktop_source in the local TOML to the folder containing the original desktop nfl_bingo package. Configure SportsGameOdds and PropLine credentials through the desktop vault or local .dev.vars. The generator verifies the scheduled matchup, checks SportsGameOdds first, and adds PropLine coverage when the primary data cannot support ten cards. It uses the quoted odds privately to choose easy named-player bingo targets. The public files contain the printable goals and tiers.

A limited pool leaves the public countdown or waiting state in place. The generator can retry during the pre-kickoff window at six-hour intervals. Keep credentials, market responses, and the local candidate cache outside the public checkout.
