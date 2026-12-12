#!/usr/bin/env python3
"""The plan as a page in your browser: the queue in the order the build chat takes it, what was done,
what waits for you, and the numbers of each day (zero tokens).

  page.py [--plan plan/<slug>] [--port 8197] [--open]
  page.py --json             print what the page shows, once, and exit

Then open http://127.0.0.1:8197 (or let --open do it). Stop it with Ctrl+C.

Why: asking a chat "where are we?" costs tokens every time and the answer is gone with the chat.
The page reads the plan's files and asks the other scripts (slices.py, questions.py, flow.py,
baton.py, usage.py), so it shows what they would say, in plain words, at no cost.

What it changes: only the order of the queue, when you drag a card or use its arrows. A move goes
through the plan's lock like every other script, is written atomically and is logged in
plan/<slug>/moves.log, so "Undo the last move" can put it back. Nothing is deleted or rewritten.
(The Numbers tab runs usage.py --days, which keeps the finished days in usage-days.json, as always.)
It listens on 127.0.0.1 only and accepts a change only from its own page.

Your own look: put CSS in plan/<slug>/page.css. The page loads it after its own styles, so you can
change the colours (the variables in :root), the fonts or the layout. Updating relay never touches it.
"""
import argparse
import datetime
import json
import re
import statistics
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import flow
import questions
import relaylib as lib
import slices

HERE = Path(__file__).resolve().parent
PORT = 8197
DAYS = 14
PICTURES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
            ".gif": "image/gif"}
KEPT = ("band", "rank", "why", "pinned", "ambiguous")   # the fields a move changes, kept for undo


# ---------------------------------------------------------------- what the page shows

def plain_reason(text, positions):
    """A reason from slices.blockers, said for someone who does not read code."""
    match = re.match(r"needs (.+)", text)
    if match:
        ids = match.group(1).split(", ")
        return "waits for " + ", ".join("%s (position %d)" % (i, positions[i]) if i in positions else i for i in ids)
    match = re.match(r"shares files with (.+)", text)
    if match:
        return "its files are in use by %s" % match.group(1)
    match = re.match(r"files unknown, cannot run next to (.+)", text)
    if match:
        return "its files are not listed, so it cannot run next to %s" % match.group(1)
    return text


def chat_line(plan):
    """Who is working on the plan right now, in one sentence, and whether anyone is."""
    on, holder = lib.baton(plan)
    if on and holder:
        return True, "Shift %s holds the baton%s." % (holder.get("shift"), ' ("%s")' % holder["title"]
                                                       if holder.get("title") else "")
    try:
        owner = (plan / ".active").read_text(encoding="utf-8").strip()
        age = time.time() - (plan / ".active").stat().st_mtime
    except OSError:
        owner, age = None, None
    if owner and age < lib.LOCK_TTL:
        return True, "A build chat is working: %s, for %d min." % (owner, age // 60)
    if on:
        return False, "The baton is on and no shift is working: the watchdog starts the next one at its next tick."
    return False, "No build chat is working: nothing starts until you open a chat and type /relay."


def card(item, position, reasons, ready):
    started = item.get("started") if item["status"] in lib.HOLDING else None
    return {"id": item["id"], "name": item.get("name") or item["title"], "title": item["title"],
            "description": item.get("description") or "", "kind": item["kind"], "status": item["status"],
            "band": item.get("band") or "planned", "position": position, "reasons": reasons, "ready": ready,
            "minutes": round(lib.minutes_since(started)) if started else None, "model": item.get("model"),
            "brief": item.get("brief"), "done_when": item.get("done_when"), "writes": item.get("writes") or [],
            "needs": item.get("needs") or [], "milestone": item.get("milestone"), "tags": item.get("tags") or [],
            "why": item.get("why"), "questions": item.get("questions") or [],
            "no_brief": item["kind"] != "user" and not (item.get("brief") or item.get("done_when"))}


def queue_view(plan, state):
    """The open slices in pick order, each with why it waits, and the counters above the list."""
    shown = [i for i in state["queue"] if i["status"] != "done"]
    positions = {item["id"]: n for n, item in enumerate((i for i in shown if i["status"] != "dropped"), 1)}
    picked, cards = [], []
    for item in shown:
        reasons, ready = [], False
        if item["status"] == "todo":
            if item["kind"] == "user":
                reasons.append("a step only you can take")
            elif item.get("band") == lib.LINE:
                reasons.append("below the finish line: it starts only when you ask")
            else:
                found = slices.blockers(plan, state, item, picked)
                if not found:
                    picked.append(item)
                    ready = True
                else:
                    other = [r for r in found if not r.startswith("no free worker")]
                    if state["config"]["max_workers"] <= 1:     # one at a time anyway: files cannot clash
                        other = [r for r in other if "files" not in r]
                    ready = not other          # it only waits for the chat to be free
                    reasons += [plain_reason(r, positions) for r in other]
        elif item["status"] in ("blocked", "parked"):
            reasons.append("%s: %s" % (item["status"], item.get("reason") or "no reason written"))
        cards.append(card(item, positions.get(item["id"]), reasons, ready))
    live = [c for c in cards if c["status"] != "dropped"]
    counters = {
        "queue": len(live),
        "can_start": len(picked),
        "waiting": sum(1 for c in live if c["status"] in ("todo", "blocked", "parked") and c["reasons"]
                       and c["kind"] != "user" and c["band"] != lib.LINE),
        "in_progress": sum(1 for c in live if c["status"] in lib.HOLDING),
        "yours": sum(1 for c in live if c["kind"] == "user"),
        "below_line": sum(1 for c in live if c["band"] == lib.LINE),
        "no_brief": sum(1 for c in live if c["no_brief"]),
        "dropped": len(cards) - len(live),
        "max_workers": state["config"]["max_workers"],
    }
    return cards, counters


def picture(plan, item):
    """The proof picture of a slice, if it is a picture file inside the project."""
    shot = item.get("shot")
    if not shot:
        return None
    root = lib.project_root(plan).resolve()
    for base in (root, plan, Path("/")):
        path = (base / shot).resolve()
        if path.suffix.lower() in PICTURES and path.is_file() and root in (path, *path.parents):
            return path
    return None


def done_view(plan, state):
    """Finished slices, newest first, grouped by the local day they were finished."""
    items = [i for i in state["queue"] + lib.archived(plan) if i["status"] == "done"]
    items.sort(key=lambda i: lib.when(i.get("finished") or "") or lib.when("1970-01-01T00:00:00+00:00"),
               reverse=True)
    days = []
    for item in items:
        finished = lib.when(item.get("finished") or "")
        day = finished.astimezone().date().isoformat() if finished else "unknown"
        if not days or days[-1]["day"] != day:
            days.append({"day": day, "items": []})
        days[-1]["items"].append({
            "id": item["id"], "name": item.get("name") or item["title"], "title": item["title"],
            "description": item.get("description") or "", "kind": item["kind"],
            "evidence": item.get("evidence") or "", "at": finished.astimezone().strftime("%H:%M") if finished else "",
            "minutes": item.get("minutes"), "attempts": item.get("attempts") or 1,
            "picture": "/picture/%s" % item["id"] if picture(plan, item) else None})
    return days, len(items)


def decide_view(plan, state):
    """What waits for the user's answer: questions saved in the plan, and the questions and provisional
    decisions of the handoffs since the last answered round (questions.py reads the same; this only reads)."""
    names = {i["id"]: i.get("name") or i["title"] for i in state["queue"]}
    saved = [{"slice": None, "name": None, "text": q} for q in state["questions"]]
    saved += [{"slice": i["id"], "name": names[i["id"]], "text": q} for i in state["queue"]
              for q in i.get("questions", [])]
    marker = lib.read_json(plan / "questions-mark.json", {})
    since = marker.get("since", time.time() - 24 * 3600)
    asked, decided = [], []
    for path in sorted((plan / "handoffs").glob("**/*-handoff.md"), key=lambda p: p.stat().st_mtime, reverse=True):
        changed = path.stat().st_mtime
        if changed < since:
            continue
        slice_id = path.name[:-len("-handoff.md")]
        when = time.strftime("%m/%d %H:%M", time.localtime(changed))
        for key, text in questions.sections(path).items():
            row = {"slice": slice_id, "name": names.get(slice_id), "at": when, "text": text}
            (asked if key == "questions" else decided).append(row)
    return {"saved": saved, "asked": asked, "decided": decided,
            "since": time.strftime("%m/%d %H:%M", time.localtime(since))}


def baton_view(plan):
    """What `baton.py status` shows, or None when the plan never had a baton."""
    if not (plan / "baton.json").is_file():
        return None
    try:
        import baton
        return json.loads(json.dumps(baton.view(plan, baton.read(plan), 8), default=str))
    except Exception as error:      # the page must not die because one part could not be read
        return {"error": "baton.py could not be read: %s" % error}


def snapshot(plan):
    state = lib.load(plan)
    cards, counters = queue_view(plan, state)
    days, done = done_view(plan, state)
    decide = decide_view(plan, state)
    working, chat = chat_line(plan)
    _, accepted, _ = lib.finish_line(state)
    return {
        "title": state.get("title") or plan.name, "read_at": lib.now().strftime("%H:%M:%S"),
        "pace": state["config"]["pace"], "finish_line": state["config"].get("finish_line"),
        "milestones": state["config"].get("milestones") or [], "accepted": accepted,
        "working": working, "chat": chat, "baton": baton_view(plan), "queue": cards, "counters": counters,
        "done": days, "done_count": done, "decide": decide,
        "for_you": {"questions": len(decide["saved"]) + len(decide["asked"]), "decisions": len(decide["decided"]),
                    "steps": counters["yours"]},
        "eta": lib.eta_line(state)}


# ---------------------------------------------------------------- the numbers of each day

def tokens(plan):
    """{day: [all, weighted, project]} in millions, from `usage.py --days`, and an error text or None."""
    try:
        result = subprocess.run([sys.executable, str(HERE / "usage.py"), "--days", str(DAYS), "--plan", str(plan)],
                                cwd=str(lib.project_root(plan)), capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.TimeoutExpired) as error:
        return {}, "usage.py did not answer: %s" % error
    found = {}
    for row in result.stdout.splitlines():
        match = re.match(r"\s+(\d{4}-\d\d-\d\d)\*?\s+(\S+)\s+(\S+)\s+(\S+)", row)
        if match:
            found[match.group(1)] = [None if v == "-" else float(v) for v in match.group(2, 3, 4)]
    return found, None if result.returncode == 0 else (result.stderr.strip() or "usage.py failed")


def stats(plan):
    state = lib.load(plan)
    items = state["queue"] + lib.archived(plan)
    today = datetime.date.today()
    wanted = [(today - datetime.timedelta(days=back)).isoformat() for back in range(DAYS - 1, -1, -1)]
    rows = {day: {"day": day, "done": 0, "seen": 0, "redone": 0, "bugs_in": 0, "bugs_fixed": 0, "hours": []}
            for day in wanted}
    for item in items:
        created, finished = lib.when(item.get("created") or ""), lib.when(item.get("finished") or "")
        if item["status"] == "done" and finished:
            row = rows.get(finished.astimezone().date().isoformat())
            if row:
                row["done"] += 1
                row["seen"] += item["kind"] in lib.VISIBLE
                row["redone"] += (item.get("attempts") or 1) > 1
                row["bugs_fixed"] += item["kind"] == "bug"
                if created:
                    row["hours"].append((finished - created).total_seconds() / 3600)
        if item["kind"] == "bug" and created:
            row = rows.get(created.astimezone().date().isoformat())
            if row:
                row["bugs_in"] += 1
    used, error = tokens(plan)
    table = []
    for day in wanted:
        row = rows[day]
        row["hours"] = round(statistics.median(row["hours"]), 1) if row["hours"] else None
        row["all"], row["weighted"], row["project"] = used.get(day) or [None, None, None]
        row["today"] = day == today.isoformat()
        table.append(row)
    measured = flow.measure(plan)
    return {"days": table, "tokens_error": error, "alarms": measured["alarms"],
            "first_time": measured["first_time"], "since_last_round": measured["deliveries_since_last_round"]}


# ---------------------------------------------------------------- the only change: the order

def log_path(plan):
    return plan / "moves.log"


def entries(plan):
    try:
        lines = log_path(plan).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    found = []
    for line in lines:
        try:
            found.append(json.loads(line))
        except ValueError:
            pass
    return found


def append(plan, entry):
    with open(log_path(plan), "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def move(plan, item_id, top=False, bottom=False, before=None):
    """Move a slice under the plan's lock; returns its new band. ValueError on a bad request."""
    with lib.edit(plan) as state:
        queue = state["queue"]
        item = next((i for i in queue if i["id"] == item_id), None)
        if item is None:
            raise ValueError("No slice with id %s in the queue." % item_id)
        index = queue.index(item)
        old = {key: item[key] for key in KEPT if key in item}
        following = queue[index + 1]["id"] if index + 1 < len(queue) else None
        band = slices.move(state, item_id, top, bottom, before)
        append(plan, {"at": lib.stamp(), "id": item_id, "index": index, "next": following, "old": old,
                      "to": "top" if top else "bottom" if bottom else "before " + before})
    return band


def undo(plan):
    """Put back the last move that was not undone yet; returns the id of the slice, or None."""
    with lib.edit(plan) as state:
        log = entries(plan)
        undone = {e["undo"] for e in log if "undo" in e}
        last = next((n for n in range(len(log) - 1, -1, -1) if "undo" not in log[n] and n not in undone), None)
        if last is None:
            return None
        entry, queue = log[last], state["queue"]
        item = next((i for i in queue if i["id"] == entry["id"]), None)
        if item is None:
            raise ValueError("%s is no longer in the queue (archived?): nothing to put back." % entry["id"])
        queue.remove(item)
        following = next((i for i in queue if i["id"] == entry.get("next")), None)
        queue.insert(queue.index(following) if following else min(entry["index"], len(queue)), item)
        for key in KEPT:
            item.pop(key, None)
        item.update(entry["old"])
        append(plan, {"at": lib.stamp(), "undo": last, "id": entry["id"]})
    return entry["id"]


# ---------------------------------------------------------------- the server

class Page(BaseHTTPRequestHandler):
    plan = None
    port = PORT
    cache = {}
    guard = threading.Lock()

    def log_message(self, *args):
        pass

    def hosts(self):
        return {"127.0.0.1:%d" % self.port, "localhost:%d" % self.port}

    def send(self, code, body, kind="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def answer(self, code, data):
        self.send(code, json.dumps(data, ensure_ascii=False, default=str))

    def do_GET(self):
        if self.headers.get("Host") not in self.hosts():     # a page on another site cannot read the plan
            return self.answer(403, {"error": "wrong host"})
        path = self.path.split("?")[0]
        try:
            if path == "/":
                return self.send(200, HTML, "text/html; charset=utf-8")
            if path == "/theme.css":
                css = self.plan / "page.css"
                return self.send(200, css.read_bytes() if css.is_file() else b"", "text/css; charset=utf-8")
            if path == "/api/data":
                return self.answer(200, snapshot(self.plan))
            if path == "/api/stats":
                with self.guard:            # one count at a time; a second visitor gets the fresh one
                    kept = self.cache.get("stats")
                    if not kept or time.time() - kept[0] > 120:
                        kept = self.cache["stats"] = (time.time(), stats(self.plan))
                return self.answer(200, kept[1])
            match = re.match(r"^/picture/([A-Za-z0-9._-]+)$", path)
            if match:
                state = lib.load(self.plan)
                item = next((i for i in state["queue"] + lib.archived(self.plan) if i["id"] == match.group(1)), None)
                found = picture(self.plan, item) if item else None
                if found:
                    return self.send(200, found.read_bytes(), PICTURES[found.suffix.lower()])
            return self.answer(404, {"error": "not found"})
        except SystemExit:
            return self.answer(500, {"error": "the plan could not be read (is state.json valid JSON?)"})

    def do_POST(self):
        origin = self.headers.get("Origin")
        if self.headers.get("Host") not in self.hosts() or origin not in {"http://" + h for h in self.hosts()}:
            return self.answer(403, {"error": "changes are accepted only from the page itself"})
        size = int(self.headers.get("Content-Length") or 0)
        if size > 4096:
            return self.answer(413, {"error": "too large"})
        try:
            body = json.loads(self.rfile.read(size) or b"{}")
            if self.path == "/api/move":
                band = move(self.plan, str(body.get("id") or ""), bool(body.get("top")), bool(body.get("bottom")),
                            body.get("before") or None)
                return self.answer(200, {"ok": True, "band": band})
            if self.path == "/api/undo":
                moved = undo(self.plan)
                return self.answer(200, {"ok": True, "id": moved} if moved else {"ok": False, "error": "nothing to undo"})
            return self.answer(404, {"error": "not found"})
        except (ValueError, TypeError) as error:
            return self.answer(400, {"error": str(error)})
        except SystemExit:
            return self.answer(500, {"error": "the plan could not be changed (is state.json valid JSON?)"})


def serve(plan, port, open_browser=False):
    Page.plan, Page.port = plan, port
    server = ThreadingHTTPServer(("127.0.0.1", port), Page)
    address = "http://127.0.0.1:%d" % server.server_address[1]
    print("The page of %s: %s  (Ctrl+C stops it)" % (plan.name, address), flush=True)
    if open_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--plan")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--open", action="store_true", help="open the page in the browser")
    parser.add_argument("--json", action="store_true", help="print the data once and exit")
    args = parser.parse_args()
    plan = lib.find_plan(args.plan)
    if args.json:
        print(json.dumps(snapshot(plan), ensure_ascii=False, indent=1, default=str))
        return
    serve(plan, args.port, args.open)


HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>relay</title>
<style>
:root { --bg:#f7f6f3; --card:#fff; --text:#1d1d1f; --muted:#6b6b70; --line:#e4e2dc; --accent:#2f6fd6;
  --accent-soft:#e3edfb; --good:#2e8540; --bad:#c0392b; --warn:#b7791f;
  --bug:#c0392b; --feature:#2f6fd6; --docs:#2e8540; --test:#7a5cc7; --chore:#6b6b70; --user:#b7791f;
  --radius:10px; --font:-apple-system, system-ui, "Segoe UI", sans-serif; --mono:ui-monospace, Menlo, monospace; }
@media (prefers-color-scheme: dark) { :root { --bg:#161618; --card:#1f1f22; --text:#ececef; --muted:#9a9aa2;
  --line:#2e2e33; --accent:#6ea1ff; --accent-soft:#1c2c47; --good:#5cc27a; --bad:#ff6b5b; --warn:#e0a84a;
  --bug:#ff6b5b; --feature:#6ea1ff; --docs:#5cc27a; --test:#a995ee; --chore:#9a9aa2; --user:#e0a84a; } }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--text); font:15px/1.45 var(--font); }
main { max-width:920px; margin:0 auto; padding:22px 16px 80px; }
h1 { font-size:22px; margin:0 0 2px; } h2 { font-size:15px; margin:22px 0 8px; } h3 { font-size:14px; margin:18px 0 6px; }
.muted { color:var(--muted); font-size:13px; } code { font:12px var(--mono); }
button, input { font:inherit; color:inherit; } button { cursor:pointer; }
:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
.box { background:var(--card); border:1px solid var(--line); border-radius:var(--radius); padding:12px 14px; margin:12px 0; }
.box.alarm { border-color:var(--bad); }
.stop { color:var(--bad); font-weight:600; } .live { color:var(--good); font-weight:600; }
.counters { display:grid; grid-template-columns:repeat(auto-fit, minmax(130px, 1fr)); gap:8px; margin:10px 0; }
.counter { background:var(--card); border:1px solid var(--line); border-radius:var(--radius); padding:8px 10px; }
.counter b { display:block; font-size:22px; } .counter span { color:var(--muted); font-size:12.5px; }
.counter.you { border-left:4px solid var(--user); }
.tabs { display:flex; gap:6px; flex-wrap:wrap; margin:16px 0 4px; }
.tabs button { border:1px solid var(--line); background:var(--card); border-radius:8px; padding:6px 12px; }
.tabs button[aria-selected=true] { background:var(--text); color:var(--bg); border-color:var(--text); }
.tools { display:flex; gap:6px; flex-wrap:wrap; align-items:center; margin:8px 0; }
.tools input[type=search] { flex:1 1 220px; padding:7px 10px; border:1px solid var(--line); border-radius:8px; background:var(--card); }
.chip { border:1px solid var(--line); background:var(--card); border-radius:99px; padding:3px 10px; font-size:13px; }
.chip[aria-pressed=true] { background:var(--accent-soft); border-color:var(--accent); }
ol.cards { list-style:none; padding:0; margin:0; }
.card { background:var(--card); border:1px solid var(--line); border-left:4px solid var(--kind, var(--chore));
  border-radius:var(--radius); padding:10px 12px; margin:6px 0; }
.card.dragging { opacity:.4; } .card.over { box-shadow:0 -3px 0 var(--accent); }
.card .top { display:flex; gap:8px; align-items:baseline; flex-wrap:wrap; font-size:13px; }
.card .pos { font-weight:600; min-width:1.5em; } .card .grip { cursor:grab; color:var(--muted); user-select:none; }
.card .kind { color:var(--kind); font-weight:600; } .card .name { font-weight:600; margin:2px 0; }
.card p { margin:4px 0; } .card .why { color:var(--warn); font-size:13.5px; } .card .ready { color:var(--good); font-size:13.5px; }
.card details { font-size:13px; color:var(--muted); } .card dl { margin:4px 0; display:grid; grid-template-columns:auto 1fr; gap:2px 10px; }
.card dt { font-weight:600; } .card dd { margin:0; white-space:pre-wrap; }
.card .moves { display:flex; gap:4px; margin-top:6px; } .card .moves button { border:1px solid var(--line); background:none; border-radius:6px; padding:1px 8px; }
.k-bug { --kind:var(--bug); } .k-feature { --kind:var(--feature); } .k-docs { --kind:var(--docs); }
.k-test { --kind:var(--test); } .k-chore { --kind:var(--chore); } .k-user { --kind:var(--user); }
.band { font-size:12px; text-transform:uppercase; letter-spacing:.04em; color:var(--muted); margin:16px 0 4px; }
.finish { border-top:2px dashed var(--accent); margin:18px 0 8px; padding-top:6px; font-size:13px; color:var(--accent); }
.done img { max-width:100%; border-radius:8px; border:1px solid var(--line); margin-top:6px; }
pre { white-space:pre-wrap; font:13px/1.45 var(--font); margin:4px 0; }
table { border-collapse:collapse; width:100%; font-size:13px; background:var(--card); }
th, td { border:1px solid var(--line); padding:5px 7px; text-align:right; } th { cursor:pointer; background:var(--bg); }
td:first-child, th:first-child { text-align:left; white-space:nowrap; }
.scroll { overflow-x:auto; }
.hidden { display:none !important; }
</style>
<link rel="stylesheet" href="/theme.css">
</head><body><main>
<header>
  <h1 id="title">relay</h1>
  <p class="muted">The build chat takes the slices from the top down and skips those that still wait for something.
  Drag a card or use its arrows: the new order is saved in state.json at once.</p>
</header>
<section id="baton"></section>
<p id="chat" class="muted"></p>
<div class="counters" id="you"></div>
<nav class="tabs" role="tablist">
  <button role="tab" data-tab="queue">Queue</button>
  <button role="tab" data-tab="done">Done</button>
  <button role="tab" data-tab="decide">To decide</button>
  <button role="tab" data-tab="stats">Numbers</button>
  <span class="muted" id="read" style="margin-left:auto"></span>
</nav>
<div class="tools" id="tools">
  <input type="search" id="search" placeholder="Search in your own words (key /)" aria-label="Search">
</div>
<section id="body"></section>
</main>
<script>
const KIND = {bug:"Bug", feature:"Feature", docs:"Docs", test:"Check", chore:"Chore", user:"Your step"};
const STATUS = {todo:"to do", doing:"in progress", review:"being checked", blocked:"blocked", parked:"parked",
  dropped:"dropped", done:"done"};
const BAND = {now:"Now", bugs:"Bugs", planned:"Planned", internal:"Internal", later:"Later"};
let data = null, stats = null, dragging = null;
let tab = ["queue", "done", "decide", "stats"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "queue";
let filter = {kind:"all", ready:false, dropped:false, q:""};
const $ = s => document.querySelector(s);
const span = m => m == null ? "" : m < 90 ? m + " min" : m < 48 * 60 ? Math.round(m / 60) + " h" : Math.round(m / 1440) + " days";
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

async function load() {
  try { const r = await fetch("/api/data"); data = await r.json(); if (data.error) throw new Error(data.error); render(); }
  catch (e) { $("#chat").textContent = "Could not read the plan: " + e.message; }
}
async function post(path, body) {
  const r = await fetch(path, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body || {})});
  const answer = await r.json();
  if (!r.ok || answer.ok === false) alert(answer.error || "The change was refused.");
  await load();
}
function matches(x) {
  if (filter.kind !== "all" && x.kind !== filter.kind) return false;
  if (!filter.q) return true;
  const words = filter.q.toLowerCase().split(/\s+/).filter(Boolean);
  const text = [x.id, x.name, x.title, x.description, x.evidence, (x.reasons || []).join(" ")].join(" ").toLowerCase();
  return words.every(w => text.includes(w));
}
function counter(n, label, you) { return `<div class="counter${you ? " you" : ""}"><b>${n}</b><span>${label}</span></div>`; }

function render() {
  document.title = data.title + ", relay"; $("#title").textContent = data.title;
  $("#read").textContent = "up to date, read " + data.read_at;
  $("#chat").textContent = data.chat + "  " + data.eta;
  $("#you").innerHTML = counter(data.for_you.questions, "open questions for you", 1) +
    counter(data.for_you.decisions, "provisional decisions to check", 1) + counter(data.for_you.steps, "steps only you can take", 1);
  renderBaton();
  document.querySelectorAll(".tabs button").forEach(b => {
    b.setAttribute("aria-selected", b.dataset.tab === tab);
    const n = {done:data.done_count, decide:data.for_you.questions + data.for_you.decisions}[b.dataset.tab];
    b.textContent = {queue:"Queue", done:"Done", decide:"To decide", stats:"Numbers"}[b.dataset.tab] + (n ? " " + n : "");
  });
  $("#tools").classList.toggle("hidden", tab === "stats");
  ({queue:renderQueue, done:renderDone, decide:renderDecide, stats:renderStats})[tab]();
}

function renderBaton() {
  const b = data.baton, el = $("#baton");
  if (!b) { el.innerHTML = ""; return; }
  if (b.error) { el.innerHTML = `<div class="box alarm">${esc(b.error)}</div>`; return; }
  const state = b.on ? `<span class="live">ON</span>` : `<span class="stop">STOPPED</span> (${esc(b.stopped_by)}: ${esc(b.stopped_why)})`;
  const tick = b.watchdog_minutes == null ? "the watchdog never ticked: is the scheduled task there?" : `the watchdog ticked ${b.watchdog_minutes} min ago`;
  const shift = r => `shift ${esc(r.shift)}, ${span(r.minutes)}, ${esc(r.finished)} finished${r.end ? ", " + esc(r.end) : ""}${r.reason ? ": " + esc(r.reason) : ""}` +
    (r.link ? ` <a href="${esc(r.link)}">open in the Claude app</a>` : "");
  const now = b.current ? `<p>Working now: ${shift(b.current)} (${b.current.alive ? "alive" : "<span class='stop'>silent</span>"})</p>` : "<p>No shift is working.</p>";
  const last = (b.history || []).map(r => `<li>${shift(r)}</li>`).join("");
  el.innerHTML = `<div class="box${b.on ? "" : " alarm"}"><b>The baton</b>: ${state}<br><span class="muted">${tick}</span>${now}` +
    (last ? `<details><summary>The last shifts</summary><ol>${last}</ol></details>` : "") + "</div>";
}

function chips(items) {
  const counts = {}; items.forEach(x => counts[x.kind] = (counts[x.kind] || 0) + 1);
  return `<button class="chip" data-kind="all" aria-pressed="${filter.kind === "all"}">All</button>` +
    Object.keys(KIND).filter(k => counts[k]).map(k =>
      `<button class="chip" data-kind="${k}" aria-pressed="${filter.kind === k}">${KIND[k]} ${counts[k]}</button>`).join("");
}

function renderQueue() {
  const c = data.counters, all = data.queue;
  const visible = all.filter(x => (filter.dropped || x.status !== "dropped") && (!filter.ready || x.ready) && matches(x));
  let html = `<div class="counters">${counter(c.queue, "slices in the queue")}${counter(c.can_start, "can start now")}` +
    `${counter(c.waiting, "wait, with the reason")}${counter(c.in_progress, "in progress")}${counter(c.below_line, "below the finish line")}` +
    `${counter(c.no_brief, "without a brief yet")}</div>`;
  const working = all.filter(x => x.status === "doing" || x.status === "review");
  if (working.length) html += `<h2>Working now</h2><ul>` + working.map(x =>
    `<li><code>${esc(x.id)}</code> ${esc(x.name)}, ${STATUS[x.status]}${x.minutes != null ? ", for " + span(x.minutes) : ""}${x.model ? ", " + esc(x.model) : ""}</li>`).join("") + "</ul>";
  html += `<h2>The queue, in the order the chat takes it</h2><div class="tools">${chips(all)}` +
    `<button class="chip" id="ready" aria-pressed="${filter.ready}">Only what can start now</button>` +
    `<button class="chip" id="dropped" aria-pressed="${filter.dropped}">Show dropped (${c.dropped})</button>` +
    `<button class="chip" id="undo">Undo the last move</button></div><ol class="cards" id="cards">`;
  let band = null, lineShown = false;
  for (const x of visible) {
    if (x.band === "later" && !lineShown) {
      lineShown = true;
      html += `<li class="finish">The finish line${data.finish_line ? ": " + esc(data.finish_line) : ""}. Below it, nothing starts unless you ask.</li>`;
    }
    if (x.band !== band) { band = x.band; html += `<li class="band">${BAND[band] || esc(band)}</li>`; }
    html += cardHtml(x);
  }
  html += "</ol>";
  if (!visible.length) html += `<p class="muted">Nothing to show with these filters.</p>`;
  $("#body").innerHTML = html;
  wireQueue();
}

function cardHtml(x) {
  const reasons = x.reasons.map(r => `<p class="why">${esc(r)}</p>`).join("") +
    (x.ready && x.status === "todo" ? `<p class="ready">${data.working ? "ready: next when the chat is free" : "ready: starts when a build chat runs"}</p>` : "");
  const rows = [["Title", x.title], ["Done when", x.done_when], ["Brief", x.brief], ["Files", x.writes.join(", ")],
    ["Needs", x.needs.join(", ")], ["Model", x.model], ["Milestone", x.milestone], ["Tags", x.tags.join(", ")],
    ["Placed", x.why], ["Questions", x.questions.join("\n")]].filter(r => r[1]);
  const movable = x.status !== "dropped";
  return `<li class="card k-${esc(x.kind)}" data-id="${esc(x.id)}" draggable="${movable}">
    <div class="top">${movable ? `<span class="grip" title="Drag to move">&#8942;&#8942;</span>` : ""}<span class="pos">${x.position || ""}</span>
    <span class="kind">${KIND[x.kind] || esc(x.kind)}</span><span class="muted">${STATUS[x.status] || esc(x.status)}</span><code class="muted">${esc(x.id)}</code></div>
    <div class="name">${esc(x.name)}</div>${x.description ? `<p>${esc(x.description)}</p>` : ""}${reasons}
    ${rows.length ? `<details><summary>Details for helpers</summary><dl>${rows.map(r => `<dt>${r[0]}</dt><dd>${esc(r[1])}</dd>`).join("")}</dl></details>` : ""}
    ${movable ? `<div class="moves"><button data-act="up" aria-label="Move up">&uarr;</button><button data-act="down" aria-label="Move down">&darr;</button><button data-act="top">First</button></div>` : ""}</li>`;
}

function wireQueue() {
  document.querySelectorAll("#body .chip[data-kind]").forEach(b => b.onclick = () => { filter.kind = b.dataset.kind; render(); });
  $("#ready").onclick = () => { filter.ready = !filter.ready; render(); };
  $("#dropped").onclick = () => { filter.dropped = !filter.dropped; render(); };
  $("#undo").onclick = () => post("/api/undo");
  const order = data.queue.filter(x => x.status !== "dropped").map(x => x.id);
  document.querySelectorAll("#cards .card").forEach(li => {
    const id = li.dataset.id;
    li.querySelectorAll(".moves button").forEach(b => b.onclick = () => {
      const i = order.indexOf(id);
      if (b.dataset.act === "top") return post("/api/move", {id, top:true});
      if (b.dataset.act === "up" && i > 0) return post("/api/move", {id, before:order[i - 1]});
      if (b.dataset.act === "down" && i < order.length - 1)
        return post("/api/move", i + 2 < order.length ? {id, before:order[i + 2]} : {id, bottom:true});
    });
    li.addEventListener("dragstart", e => { dragging = id; li.classList.add("dragging"); e.dataTransfer.setData("text/plain", id); });
    li.addEventListener("dragend", () => { dragging = null; li.classList.remove("dragging"); });
    li.addEventListener("dragover", e => { if (dragging && dragging !== id) { e.preventDefault(); li.classList.add("over"); } });
    li.addEventListener("dragleave", () => li.classList.remove("over"));
    li.addEventListener("drop", e => { e.preventDefault(); li.classList.remove("over");
      const moved = e.dataTransfer.getData("text/plain"); if (moved && moved !== id) post("/api/move", {id:moved, before:id}); });
  });
}

function renderDone() {
  const all = data.done.flatMap(d => d.items);
  let html = `<div class="tools">${chips(all)}</div>`;
  for (const day of data.done) {
    const items = day.items.filter(matches);
    if (!items.length) continue;
    const label = day.day === "unknown" ? "Without a date" : new Date(day.day + "T12:00").toLocaleDateString(undefined, {weekday:"short", day:"numeric", month:"short", year:"numeric"});
    html += `<h3>${label} <span class="muted">${items.length} done</span></h3><ol class="cards">` + items.map(x =>
      `<li class="card done k-${esc(x.kind)}"><div class="top"><span class="kind">${KIND[x.kind] || esc(x.kind)}</span><span class="muted">${esc(x.at)}</span><code class="muted">${esc(x.id)}</code>` +
      `${x.attempts > 1 ? `<span class="why">redone, ${x.attempts} attempts</span>` : ""}</div><div class="name">${esc(x.name)}</div>` +
      `${x.description ? `<p>${esc(x.description)}</p>` : ""}${x.evidence ? `<p class="muted">Checked: ${esc(x.evidence)}</p>` : ""}` +
      `${x.picture ? `<img loading="lazy" src="${esc(x.picture)}" alt="Proof picture of ${esc(x.id)}">` : ""}</li>`).join("") + "</ol>";
  }
  if (!data.done.length) html += `<p class="muted">Nothing is done yet.</p>`;
  $("#body").innerHTML = html;
  document.querySelectorAll("#body .chip[data-kind]").forEach(b => b.onclick = () => { filter.kind = b.dataset.kind; render(); });
}

function renderDecide() {
  const d = data.decide, q = filter.q.toLowerCase();
  const keep = r => !q || [r.slice, r.name, r.text].join(" ").toLowerCase().includes(q);
  const who = r => r.slice ? `<code>${esc(r.slice)}</code> ${esc(r.name || "")}` : "general";
  let html = `<p class="muted">Answer in a build chat: type <code>/relay questions</code>. This page only shows them. Handoffs are read since ${esc(d.since)}, the last answered round.</p>`;
  html += `<h2>Questions saved in the plan: ${d.saved.length}</h2>` + (d.saved.filter(keep).map(r => `<div class="box">${who(r)}<pre>${esc(r.text)}</pre></div>`).join("") || `<p class="muted">None.</p>`);
  html += `<h2>Questions from the handoffs: ${d.asked.length}</h2>` + (d.asked.filter(keep).map(r => `<div class="box">${who(r)} <span class="muted">${esc(r.at)}</span><pre>${esc(r.text)}</pre></div>`).join("") || `<p class="muted">None.</p>`);
  html += `<h2>Provisional decisions to check: ${d.decided.length}</h2><p class="muted">A helper decided these alone so the work could go on. Say if one is wrong.</p>` +
    (d.decided.filter(keep).map(r => `<div class="box">${who(r)} <span class="muted">${esc(r.at)}</span><pre>${esc(r.text)}</pre></div>`).join("") || `<p class="muted">None.</p>`);
  $("#body").innerHTML = html;
}

const COLUMNS = [["day","Day",0],["done","Done",1],["seen","You can see it",1],["redone","Redone",-1],["bugs_in","Bugs reported",-1],
  ["bugs_fixed","Bugs fixed",1],["hours","Median hours to done",-1],["all","Tokens, all (M)",0],["weighted","Weighted (M)",0],["project","This project (M)",0]];
let sortBy = "day", sortDown = true;
async function renderStats() {
  if (!stats) {
    $("#body").innerHTML = `<p class="muted">Counting the days (a few seconds, the tokens take longest)...</p>`;
    try { stats = await (await fetch("/api/stats")).json(); } catch (e) { $("#body").textContent = "Could not count: " + e.message; return; }
    if (tab !== "stats") return;
  }
  const rows = [...stats.days].sort((a, b) => { const x = a[sortBy], y = b[sortBy];
    const r = x == null ? 1 : y == null ? -1 : x < y ? -1 : x > y ? 1 : 0; return sortDown ? -r : r; });
  const active = stats.days.filter(r => r.done || r.bugs_in);
  const shade = (key, dir, v) => {
    if (!dir || v == null) return "";
    const vals = active.map(r => r[key]).filter(x => x != null).sort((a, b) => a - b);
    if (vals.length < 3 || vals[0] === vals[vals.length - 1]) return "";
    const med = vals[Math.floor(vals.length / 2)], t = v === med ? 0 : v > med ? (v - med) / (vals[vals.length - 1] - med) : -(med - v) / (med - vals[0]);
    const good = t * dir; return `background:color-mix(in srgb, ${good > 0 ? "var(--good)" : "var(--bad)"} ${Math.round(Math.abs(good) * 35)}%, transparent)`;
  };
  let html = `<p class="muted">Each finished day of the last two weeks. Colours go per column from the worst day (red) through the median to the best (green); only days with work are compared. Click a header to sort.</p>`;
  if (stats.alarms.length) html += `<div class="box alarm">${stats.alarms.map(esc).join("<br>")}</div>`;
  html += `<div class="scroll"><table><thead><tr>${COLUMNS.map(c => `<th data-key="${c[0]}">${c[1]}${sortBy === c[0] ? (sortDown ? " &darr;" : " &uarr;") : ""}</th>`).join("")}</tr></thead><tbody>` +
    rows.map(r => `<tr>${COLUMNS.map(c => { const v = r[c[0]]; const active = r.done || r.bugs_in;
      return `<td style="${active ? shade(c[0], c[2], v) : ""}">${c[0] === "day" ? esc(v) + (r.today ? " (today)" : "") : v == null ? "-" : esc(v)}</td>`; }).join("")}</tr>`).join("") +
    `</tbody></table></div>`;
  const f = stats.first_time;
  html += `<p class="muted">Bugs fixed at the first attempt: ${f.one_attempt} of ${f.bugs}${f.more.length ? " (more attempts: " + esc(f.more.join(", ")) + ")" : ""}. Done since the last report round: ${stats.since_last_round}.</p>`;
  html += `<p class="muted">Tokens are estimated from the Claude Code transcripts on this computer (usage.py --days). Weighted uses the ratios between API prices: a measure of effort you can compare between days, not a bill. Speed and instability sit side by side because AI raises both (the DORA research).${stats.tokens_error ? " Tokens: " + esc(stats.tokens_error) : ""}</p>`;
  $("#body").innerHTML = html;
  document.querySelectorAll("th[data-key]").forEach(th => th.onclick = () => {
    if (sortBy === th.dataset.key) sortDown = !sortDown; else { sortBy = th.dataset.key; sortDown = true; } renderStats(); });
}

document.querySelectorAll(".tabs button").forEach(b => b.onclick = () => { tab = b.dataset.tab; filter.kind = "all"; location.hash = tab; render(); });
window.addEventListener("hashchange", () => { const t = location.hash.slice(1); if (["queue", "done", "decide", "stats"].includes(t) && t !== tab) { tab = t; render(); } });
$("#search").oninput = e => { filter.q = e.target.value.trim(); render(); };
document.addEventListener("keydown", e => { if (e.key === "/" && document.activeElement.tagName !== "INPUT") { e.preventDefault(); $("#search").focus(); } });
setInterval(() => { if (!dragging && !document.hidden && document.activeElement.id !== "search") load(); }, 30000);
load();
</script>
</body></html>
"""

if __name__ == "__main__":
    main()
