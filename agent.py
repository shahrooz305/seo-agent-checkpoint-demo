#!/usr/bin/env python3
"""SEO keyword-report agent with checkpoint/resume across browser restarts.

Each run:
  1. Reads output/checkpoint.json (if present) and skips keywords already done.
  2. Launches a real Chromium browser with a persistent profile
     (Playwright launch_persistent_context on ./browser-profile).
  3. Visits the public page for each remaining keyword, extracts SEO fields,
     appends one row to output/keyword_report.csv and updates
     output/checkpoint.json immediately after every keyword.
  4. Closes the browser cleanly.

--stop-after N simulates a crash/stop in the middle of the job: after N
keywords have been completed in total, the browser is shut down fully and the
process exits. Running the script again (without --stop-after) starts a new
browser process and continues from the checkpoint.
"""
import argparse
import csv
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output"
REPORT = OUT / "keyword_report.csv"
CHECKPOINT = OUT / "checkpoint.json"
PROFILE = ROOT / "browser-profile"
DOCS = ROOT / "docs"

FIELDS = [
    "n", "slug", "keyword", "url", "http_status", "title", "meta_description",
    "meta_description_source", "h1", "word_count", "collected_at_utc", "browser_pid",
]


def now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def browser_main_pid():
    """PID of the Chromium main process using our persistent profile.

    The main browser process has --user-data-dir=<profile> on its command line
    and no --type= flag (renderer, GPU and utility children carry --type=...).
    Uses `ps`, so it works on Linux and macOS.
    """
    import subprocess
    out = subprocess.run(["ps", "-axo", "pid=,args="], capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        pid, args = int(parts[0]), parts[1]
        if pid == os.getpid() or "--type=" in args:
            continue
        if f"--user-data-dir={PROFILE}" in args:
            return pid
    return None


def load_checkpoint():
    if CHECKPOINT.exists():
        return json.loads(CHECKPOINT.read_text())
    return {"completed_slugs": [], "row_count": 0, "runs": []}


def save_checkpoint(cp):
    tmp = CHECKPOINT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cp, indent=2) + "\n")
    tmp.replace(CHECKPOINT)


def read_rows():
    if not REPORT.exists():
        return []
    with REPORT.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def append_row(row):
    new = not REPORT.exists()
    with REPORT.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)
        f.flush()
        os.fsync(f.fileno())


def extract(page):
    return page.evaluate(
        """() => {
          const meta = document.querySelector('meta[name="description"]');
          const og = document.querySelector('meta[property="og:description"]');
          const h1 = document.querySelector('h1');
          const main = document.querySelector('main') || document.body;
          const text = (main && main.innerText) ? main.innerText : '';
          let desc = '', src = '';
          if (meta && meta.content.trim()) { desc = meta.content.trim(); src = 'meta[name=description]'; }
          else if (og && og.content.trim()) { desc = og.content.trim(); src = 'meta[property=og:description]'; }
          return {
            title: document.title.trim(),
            meta_description: desc,
            meta_description_source: src,
            h1: h1 ? h1.innerText.trim().replace(/\\s+/g, ' ') : '',
            word_count: text.split(/\\s+/).filter(Boolean).length,
          };
        }"""
    )


def dismiss_cookie_banner(page):
    """GOV.UK shows a cookie banner on a fresh profile. Reject optional cookies if shown."""
    try:
        btn = page.get_by_role("button", name="Reject additional cookies")
        if btn.count() and btn.first.is_visible():
            btn.first.click()
            page.wait_for_timeout(300)
    except Exception:
        pass


def banner(page, text):
    """Draw a small status banner on the page so screenshots show run state."""
    page.evaluate(
        """(t) => {
          let b = document.getElementById('seo-demo-banner');
          if (!b) {
            b = document.createElement('div');
            b.id = 'seo-demo-banner';
            b.style.cssText = 'position:fixed;bottom:0;left:0;right:0;z-index:2147483647;'
              + 'background:#0b2545;color:#fff;font:bold 16px sans-serif;padding:10px 16px;';
            document.body.appendChild(b);
          }
          b.textContent = t;
        }""",
        text,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stop-after", type=int, default=None,
                    help="Stop and fully close the browser once this many keywords are completed in total.")
    ap.add_argument("--reset", action="store_true",
                    help="Delete output/ report and checkpoint to start a fresh demo.")
    ap.add_argument("--headed", action="store_true", help="Show the browser window (default: headless).")
    ap.add_argument("--screenshot", default=None,
                    help="Save a screenshot of the last page visited in this run to this path (e.g. docs/run1.png).")
    args = ap.parse_args()

    OUT.mkdir(exist_ok=True)
    if args.reset:
        for p in (REPORT, CHECKPOINT):
            if p.exists():
                p.unlink()
        print("[reset] removed previous report and checkpoint")

    keywords = json.loads((ROOT / "keywords.json").read_text())
    cp = load_checkpoint()
    done = set(cp["completed_slugs"])
    rows = read_rows()
    done |= {r["slug"] for r in rows}  # never write a row twice, even if checkpoint is stale

    run_no = len(cp["runs"]) + 1
    print(f"=== Run {run_no} started {now()} ===")
    if done:
        print(f"[checkpoint] found {CHECKPOINT.relative_to(ROOT)}: {len(done)} keyword(s) already completed: "
              + ", ".join(k["slug"] for k in keywords if k["slug"] in done))
    else:
        print("[checkpoint] none found, starting from the first keyword")

    todo = [k for k in keywords if k["slug"] not in done]
    for k in keywords:
        if k["slug"] in done:
            print(f"[skip] {k['slug']} (already in report)")
    if not todo:
        print("[done] all keywords already completed; nothing to do")
        return 0

    exit_code = 0
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE),
            headless=not args.headed,
            viewport={"width": 1280, "height": 800},
        )
        pid = browser_main_pid()
        if pid is None:
            ctx.close()
            raise SystemExit("[error] could not find the browser PID for the persistent profile")
        print(f"[browser] launched persistent Chromium, profile={PROFILE.name}/, browser PID={pid}")
        run = {"run": run_no, "browser_pid": pid, "started_at_utc": now(),
               "completed_this_run": [], "stopped_early": False}
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        completed_total = len(done)
        try:
            for k in todo:
                resp = page.goto(k["url"], wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(800)
                dismiss_cookie_banner(page)
                data = extract(page)
                completed_total += 1
                row = {
                    "n": completed_total, "slug": k["slug"], "keyword": k["keyword"], "url": k["url"],
                    "http_status": resp.status if resp else "", **data,
                    "collected_at_utc": now(), "browser_pid": pid,
                }
                banner(page, f"SEO keyword-report demo | Run {run_no} | browser PID {pid} | "
                             f"completed {completed_total}/{len(keywords)}: {k['keyword']}")
                append_row(row)
                cp["completed_slugs"].append(k["slug"])
                cp["row_count"] = len(read_rows())
                cp["last_browser_pid"] = pid
                cp["updated_at_utc"] = now()
                if run not in cp["runs"]:
                    cp["runs"].append(run)
                run["completed_this_run"].append(k["slug"])
                save_checkpoint(cp)
                print(f"[saved] {completed_total}/{len(keywords)} {k['slug']}: HTTP {row['http_status']} | "
                      f"title=\"{row['title']}\" | words={row['word_count']} | PID {pid}")

                if args.stop_after is not None and completed_total >= args.stop_after \
                        and completed_total < len(keywords):
                    run["stopped_early"] = True
                    print(f"[stop-after {args.stop_after}] simulated stop: {completed_total} done, "
                          f"{len(keywords) - completed_total} remaining")
                    break
        except Exception as e:  # keep checkpoint as-is so the next run can resume
            exit_code = 1
            print(f"[error] {e}", file=sys.stderr)
        finally:
            if args.screenshot:
                shot = ROOT / args.screenshot
                shot.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(shot))
                print(f"[screenshot] saved {shot.relative_to(ROOT)}")
            run["ended_at_utc"] = now()
            if run not in cp["runs"]:
                cp["runs"].append(run)
            save_checkpoint(cp)
            ctx.close()
            alive = pid is not None and Path(f"/proc/{pid}").exists()
            print(f"[browser] closed persistent Chromium (PID {pid}); process still alive: {alive}")

    total = len(read_rows())
    slugs = [r["slug"] for r in read_rows()]
    print(f"[report] {REPORT.relative_to(ROOT)} has {total} row(s), {len(set(slugs))} unique slug(s)")
    if total >= len(keywords):
        print("[done] keyword report complete")
    else:
        print(f"[paused] {len(keywords) - total} keyword(s) left; run again to resume")
    print(f"=== Run {run_no} finished {now()} ===")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
