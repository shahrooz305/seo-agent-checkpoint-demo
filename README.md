# SEO keyword-report agent that resumes after a browser restart

A small, self-contained Python agent that builds an SEO keyword report with a **real persistent Chromium browser** (Playwright `launch_persistent_context`) and **picks up where it left off after the browser is fully shut down and started again**.

No API keys, no logins, no paid services. It only reads 6 public GOV.UK pages.

## What this demonstrates

1. The agent reads `keywords.json` (6 UK driving-test keywords, each mapped to its public GOV.UK page).
2. It launches Chromium with a persistent profile directory (`browser-profile/`).
3. For each keyword it opens the page and records: HTTP status, title, meta description (falls back to `og:description` when a page has no `meta[name=description]`), H1, word count of the main content, UTC timestamp, and the **browser process ID (PID)**.
4. **After every keyword** it appends one row to `output/keyword_report.csv` and rewrites `output/checkpoint.json` (completed slugs, row count, last browser PID, per-run history, timestamps). Writes are flushed to disk immediately.
5. `--stop-after 3` simulates the job being interrupted halfway: after 3 keywords the browser is closed completely (the process exits) and the script stops.
6. Running the script again starts a **new browser process with the same persistent profile**, reads `checkpoint.json`, skips the 3 finished keywords, collects keywords 4 to 6, and finishes the report with 6 unique rows and no duplicates. A keyword is skipped if it is in the checkpoint **or** already in the CSV, so a stale checkpoint cannot create duplicates.

## Reproduce it (about 2 minutes)

Requires Python 3.9+ on Linux or macOS (the PID lookup uses `ps`).

```bash
git clone https://github.com/shahrooz305/seo-agent-checkpoint-demo.git
cd seo-agent-checkpoint-demo
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

**Run 1: collect 3 keywords, then stop and shut the browser down**

```bash
python agent.py --reset --stop-after 3 --screenshot docs/run1-before-restart.png
cat output/checkpoint.json      # 3 completed_slugs, row_count 3
cat output/keyword_report.csv   # header + 3 rows
```

**Run 2: fresh browser, resume from the checkpoint**

```bash
python agent.py --screenshot docs/run2-after-restart.png
```

Expected in Run 2:

- `[checkpoint] found output/checkpoint.json: 3 keyword(s) already completed`
- `[skip]` lines for the first 3 keywords
- a **different browser PID** from Run 1
- `[saved] 4/6`, `[saved] 5/6`, `[saved] 6/6`
- `[report] output/keyword_report.csv has 6 row(s), 6 unique slug(s)`

**Verify**

```bash
python -c "import csv; r=list(csv.DictReader(open('output/keyword_report.csv'))); print(len(r), 'rows,', len({x['slug'] for x in r}), 'unique slugs')"
# 6 rows, 6 unique slugs

python agent.py   # running again adds nothing: all 6 are skipped
```

Other options: `--headed` shows the browser window; `--reset` deletes the report and checkpoint to start over.

## Results from our verified run (23 Dec 2026)

Full terminal output: [`docs/run-log.txt`](docs/run-log.txt)

| Step | Browser PID | Keywords collected in this run | Rows in CSV after the run |
|---|---|---|---|
| Run 1 (`--stop-after 3`) | 904831 | book-driving-test, change-driving-test, driving-test-cost | 3 |
| Browser shutdown | none running (checked with `ps`) | | 3 |
| Run 2 (resume) | 904947 (new process) | cancel-driving-test, driving-test, check-driving-test | 6 (6 unique) |
| Run 3 (extra check) | no browser launched | none, all 6 skipped | 6 (6 unique) |

### Run 1: stopped after 3 of 6 (browser PID 904831)

![Run 1, stopped after 3 of 6 keywords, browser PID 904831](docs/run1-before-restart.png)

`output/checkpoint.json` after Run 1:

```json
{
  "completed_slugs": ["book-driving-test", "change-driving-test", "driving-test-cost"],
  "row_count": 3,
  "last_browser_pid": 904831,
  "runs": [
    {"run": 1, "browser_pid": 904831, "completed_this_run": ["book-driving-test", "change-driving-test", "driving-test-cost"], "stopped_early": true}
  ]
}
```

(Shortened; the file also stores UTC start, end and update timestamps. Full copy: [`docs/sample-checkpoint.json`](docs/sample-checkpoint.json).)

### Run 2: resumed in a new browser (PID 904947), finished 6 of 6

![Run 2, resumed after restart, browser PID 904947, completed 6 of 6](docs/run2-after-restart.png)

The dark bar at the bottom of each screenshot is drawn by the agent and shows the run number, the browser PID and progress.

### Final `output/keyword_report.csv`

| n | keyword | HTTP | title | H1 | words | browser PID |
|---|---|---|---|---|---|---|
| 1 | book driving test | 200 | Book your driving test - GOV.UK | Book your driving test | 562 | 904831 |
| 2 | change driving test date | 200 | Change your driving test appointment - GOV.UK | Change your driving test appointment | 901 | 904831 |
| 3 | driving test cost | 200 | Driving test costs - GOV.UK | Driving test costs | 464 | 904831 |
| 4 | cancel driving test | 200 | Cancel your driving test - GOV.UK | Cancel your driving test | 711 | 904947 |
| 5 | driving test | 200 | Driving test: cars: Booking your test - GOV.UK | Driving test: cars | 341 | 904947 |
| 6 | check driving test appointment | 200 | Check your driving test appointment details - GOV.UK | Check your driving test appointment details | 397 | 904947 |

The CSV also contains the URL, meta description, which meta tag it came from, and the UTC collection time. Full copy: [`docs/sample-keyword_report.csv`](docs/sample-keyword_report.csv).

Your PIDs, timestamps and word counts will differ slightly (GOV.UK content changes over time), but the pattern is the same: 3 rows after Run 1, a new PID in Run 2, 3 skips, and 6 unique rows at the end.

## Files

| File | Purpose |
|---|---|
| `agent.py` | The agent (Playwright persistent context, CSV + checkpoint writes, resume logic) |
| `keywords.json` | The 6 keywords and their public GOV.UK URLs |
| `requirements.txt` | Python dependency (Playwright) |
| `output/` | Report and checkpoint from the latest run (committed from our verified run) |
| `docs/` | Screenshots, full run log, sample report and checkpoint |

## Scope and honesty notes

- This demo runs on a normal Linux machine. It shows the checkpoint and resume behaviour of the SEO agent; it was not run inside an InstaBox machine.
- `--stop-after` is a clean simulated stop (browser closed normally). Because every keyword is saved to disk as soon as it is collected, a hard crash loses at most the keyword in progress.
- The persistent profile keeps browser state (such as cookies) between runs. Resume itself comes from `checkpoint.json` and the CSV on disk.
