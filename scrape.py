#!/usr/bin/env python3
"""
Scrapes tulospalvelu.basket.fi for each team in TEAMS and writes data.json
with everything render.py needs (one entry per team under "teams").

Only reads public, rendered pages on tulospalvelu.basket.fi (allowed by its
robots.txt — only /person/ is disallowed there). Does NOT call the
koripallo-api.torneopal.net REST API directly: that host's robots.txt
disallows it, so we go through the same rendered pages a browser would.
"""
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote_plus

from playwright.sync_api import sync_playwright

CLUB_ID = "1515"
SEASON = "2026-2027"
BASE = "https://tulospalvelu.basket.fi"
OUT = Path(__file__).parent / "data.json"

# Every team this site builds. Same club & season for both; add more teams
# here (id + title, as they appear in tulospalvelu.basket.fi's own URLs) to
# cover additional squads.
#
# "display" overrides what the page shows a person (tab label, header,
# "us" side of each game row, slug) while "title" stays the exact string
# tulospalvelu.basket.fi itself uses for the team (needed for matching
# against raw scraped game text). Used both when the site's own name
# would be confusing (the "Honka"/"Kelohalot-75" case below) and just to
# keep every tab's naming consistent (dash before the number).
TEAMS = [
    {"id": "815", "title": "Honka 3", "display": "Honka-3"},
    {"id": "4739251", "title": "Kelohalot-35"},
    {"id": "4739249", "title": "Kelohalot-50"},
    {"id": "1569", "title": "Kelohalot 55", "display": "Kelohalot-55"},
    {"id": "5751364", "title": "Kelohalot 65", "display": "Kelohalot-65"},
    {"id": "5754251", "title": "Kelohalot70", "display": "Kelohalot-70"},
    # tulospalvelu.basket.fi's own name for this team is just "Honka" (not
    # "Kelohalot-75" or similar) - "title" has to be that exact string since
    # it's what the site's own game listings use to say who's playing, but
    # "display" lets the page show it as the requested "Kelohalot-75"
    # instead, so it isn't confused with the separate "Honka 3" team above.
    {"id": "5754379", "title": "Honka", "display": "Kelohalot-75"},
]

# The site writes dates as "la 12.9." within the season's first calendar
# year, but once a game falls in the season's second calendar year (e.g.
# a January 2027 fixture for the 2026-2027 season) it appends a 2-digit
# year to disambiguate: "su 17.1.27". Both forms must match, or every
# game dated in the new year silently disappears from parsing.
WEEKDAY_DATE_RE = re.compile(r"^(ma|ti|ke|to|pe|la|su)\s+(\d{1,2}\.\d{1,2}\.(?:\d{2})?)$")
TIME_RE = re.compile(r"^\d{1,2}:\d{2}$")


def norm_lines(text):
    lines = [l.strip() for l in text.split("\n")]
    return [l for l in lines if l != ""]


def goto_text(page, url, wait_selector=None, settle=1200):
    page.goto(url, wait_until="networkidle", timeout=45000)
    if wait_selector:
        try:
            page.wait_for_selector(wait_selector, timeout=15000)
        except Exception:
            pass
    page.wait_for_timeout(settle)
    return page.inner_text("body")


def parse_results(lines):
    games = []
    i, n = 0, len(lines)
    while i < n:
        m = WEEKDAY_DATE_RE.match(lines[i])
        if m:
            weekday, date = m.groups()
            competition = lines[i - 1] if i > 0 else None
            idx = i + 1
            time_s = None
            if idx < n and TIME_RE.match(lines[idx]):
                time_s = lines[idx]
                idx += 1
            venue = lines[idx] if idx < n else None
            idx += 1
            try:
                team_a = lines[idx]; idx += 1
                score_a = int(lines[idx]); idx += 1
                idx += 1  # "–"
                score_b = int(lines[idx]); idx += 1
                team_b = lines[idx]; idx += 1
            except (ValueError, IndexError):
                i += 1
                continue
            attendance = None
            if idx < n and lines[idx].startswith("Yleisö"):
                idx += 1
                if idx < n and lines[idx].isdigit():
                    attendance = int(lines[idx])
                    idx += 1
            games.append({
                "weekday": weekday, "date": date, "time": time_s,
                "competition": competition, "venue": venue,
                "teamA": team_a, "scoreA": score_a,
                "scoreB": score_b, "teamB": team_b,
                "attendance": attendance,
            })
            i = idx
        else:
            i += 1
    return games


def parse_fixture(lines):
    games = []
    i, n = 0, len(lines)
    while i < n:
        m = WEEKDAY_DATE_RE.match(lines[i])
        if m:
            weekday, date = m.groups()
            idx = i + 1
            time_s = None
            if idx < n and TIME_RE.match(lines[idx]):
                time_s = lines[idx]
                idx += 1
            venue = lines[idx] if idx < n else None
            idx += 1
            team_a = lines[idx] if idx < n else None
            idx += 1
            # Exactly one line follows team A before team B: either a plain
            # "–" separator (normal upcoming game), or a note such as
            # "Ottelu siirtyy" (postponed game). Never scan further than
            # that — anything past team B may be the next game's heading
            # or, for the last entry on the page, the site footer.
            notes = []
            sep_or_note = lines[idx] if idx < n else None
            idx += 1
            if sep_or_note is not None and sep_or_note != "–":
                notes = [sep_or_note]
            team_b = lines[idx] if idx < n else None
            idx += 1
            games.append({
                "weekday": weekday, "date": date, "time": time_s,
                "venue": venue, "teamA": team_a, "teamB": team_b,
                "notes": notes,
            })
            i = idx
        else:
            i += 1
    return games


PLAYERS_DOM_JS = """() => {
    // The /players table's columns are #, Nimi, O (games), P (points), an
    // always-empty spacer column, V (fouls). Reading plain text and
    // re-tokenizing on whitespace collapses that empty column away, which
    // silently misaligned O/P/V onto the wrong fields (and glued the
    // jersey number onto the name) for every player who had played a game.
    // Reading cells by position avoids that entirely.
    const tables = document.querySelectorAll('table');
    for (const t of tables) {
        const headerCells = Array.from(t.querySelectorAll('thead th, thead td')).map(c => c.textContent.trim());
        if (!headerCells.join('|').includes('Nimi')) continue;
        const rows = t.querySelectorAll('tbody tr');
        const out = [];
        for (const r of rows) {
            const cells = Array.from(r.children).map(c => c.textContent.trim());
            if (cells.length < 4) continue;
            const name = cells[1];
            if (!name) continue;
            const toNum = (s) => (s === '' || s === undefined ? null : parseInt(s, 10));
            out.push({
                name: name,
                games: toNum(cells[2]),
                points: toNum(cells[3]),
                fouls: cells.length > 5 ? toNum(cells[5]) : null,
            });
        }
        return out;
    }
    return null;
}"""


def scrape_players_dom(page, url):
    """Season totals from /players, read straight from the table DOM (see
    PLAYERS_DOM_JS for why this replaced the old text-based parser).
    Returns {name: {games, points, fouls}}."""
    page.goto(url, wait_until="networkidle", timeout=45000)
    page.wait_for_timeout(800)
    rows = page.evaluate(PLAYERS_DOM_JS)
    out = {}
    for r in rows or []:
        out[r["name"]] = {
            "games": r["games"] or 0,
            "points": r["points"] or 0,
            "fouls": r["fouls"],
        }
    return out


def scrape_subtitle(page):
    """Reads the league/category name the site shows next to the team's name
    (e.g. "Miesten III divisioona, Eteläinen alue" or "Miehet 50-vuotiaat
    Eteläinen alue") straight from the page header, rather than hardcoding
    one subtitle per team. Call right after navigating to a team page."""
    try:
        return page.evaluate(
            "() => (document.querySelector('.teamcategory') || {}).textContent"
        ).strip()
    except Exception:
        return ""


STANDINGS_DOM_JS = """() => {
    // The /team/{id}/info page's first table is the whole division's
    // standings (every team in the league, not just this one). Columns:
    // #, an expand-icon column (always empty), Joukkue (team), O (played),
    // V (wins), T (losses), Teht (points for-against), P (league points),
    // "5 viim" (last 5 results as a run of V/H letters), Seuraava (next
    // opponent, prefixed "vs"/"@" for home/away with no space - glued
    // straight onto the name).
    const table = document.querySelector('table');
    if (!table) return [];
    const rows = Array.from(table.querySelectorAll('tbody tr'));
    return rows.map(tr => {
        const c = Array.from(tr.children).map(td => td.textContent.replace(/\\s+/g, ' ').trim());
        const nextRaw = c[9] || '';
        let nextHome = null, nextOpp = '';
        if (nextRaw.startsWith('vs')) { nextHome = true; nextOpp = nextRaw.slice(2); }
        else if (nextRaw.startsWith('@')) { nextHome = false; nextOpp = nextRaw.slice(1); }
        return {
            rank: c[0], team: c[2], played: c[3], wins: c[4], losses: c[5],
            scores: c[6], points: c[7], last5: c[8],
            nextHome: nextHome, nextOpp: nextOpp,
        };
    });
}"""


def scrape_standings(page, team_id, team_title):
    """Scrapes the whole division's standings table from this team's /info
    page. Returns a list of row dicts (one per team in the division), or
    [] if the table couldn't be found/parsed."""
    url = f"{BASE}/team/{team_id}/info?title={quote_plus(team_title)}&club_id={CLUB_ID}&season={SEASON}"
    try:
        page.goto(url, wait_until="networkidle", timeout=45000)
        page.wait_for_timeout(900)
        rows = page.evaluate(STANDINGS_DOM_JS)
        return rows or []
    except Exception as e:
        print(f"[{team_title}] standings FAILED ({e}) — leaving empty", file=sys.stderr)
        return []


LINEUPS_DOM_JS = """(teamTitle) => {
    // Vuetify's v-data-table wraps every cell's text in two sub-divs even
    // at desktop widths: .v-data-table__td-title (a hidden header label,
    // e.g. "Nimi") and .v-data-table__td-value (the actual row value).
    // Reading a cell's whole textContent silently concatenates both (e.g.
    // "NimiJuntunen Niko" instead of "Juntunen Niko", with numeric cells
    // like "P0" failing to parseInt at all) - read the value sub-div only,
    // falling back to the raw cell text if that structure isn't there.
    const cellValue = (cell) => {
        const v = cell.querySelector('.v-data-table__td-value');
        return (v ? v.textContent : cell.textContent).trim();
    };
    const lists = document.querySelectorAll('.playerlist');
    for (const list of lists) {
        const teamName = (list.querySelector('.teamname') || {}).textContent;
        if (!teamName || teamName.trim() !== teamTitle) continue;
        const rows = list.querySelectorAll('.activeplayers tbody tr');
        const out = [];
        for (const r of rows) {
            const cells = Array.from(r.children);
            if (cells.length < 4) continue;
            const jerseyCell = cells[0];
            const nameCell = cells[1];
            const ptsCell = cells[2];
            const foulsCell = cells[3];
            let name = cellValue(nameCell);
            name = name.replace(/\\s*\\|\\s*C\\s*$/, '');
            const pts = parseInt(cellValue(ptsCell), 10);
            const fouls = parseInt(cellValue(foulsCell), 10);
            out.push({
                name: name,
                pts: isNaN(pts) ? null : pts,
                fouls: isNaN(fouls) ? null : fouls,
                starting: !!jerseyCell.querySelector('.starting'),
            });
        }
        return out;
    }
    return null;
}"""


def goto_lineups_dom(page, mid, honka_title):
    """Loads a match's /lineups page and reads Honka's roster straight from
    the DOM (not plain text), because starting-five status is shown only via
    a CSS class (`.starting`) on the jersey-number span — invisible to
    inner_text(). Returns a list of {name, pts, fouls, starting} dicts for
    Honka's table, or None if the lineups boxscore isn't on the page at all
    (needs an /events fallback)."""
    page.goto(f"{BASE}/match/{mid}/lineups", wait_until="networkidle", timeout=45000)
    page.wait_for_timeout(800)
    rows = page.evaluate(LINEUPS_DOM_JS, honka_title)
    return rows if rows else None


def parse_events_fallback(text, known_honka_names):
    """Best-effort per-player points from the play-by-play feed, used only
    when a game's /lineups page has no boxscore at all."""
    lines = norm_lines(text)
    pts = {}
    participants = set()
    name_re = re.compile(r"^#-?\d+\s+(.+)$")
    for i, line in enumerate(lines):
        m = name_re.match(line)
        if not m:
            continue
        raw_name = m.group(1).strip()
        # events show fuller names; match against known roster by prefix
        match = next((n for n in known_honka_names if raw_name == n or raw_name.startswith(n)), None)
        if not match:
            continue
        participants.add(match)
        if i + 1 < len(lines) and re.fullmatch(r"\d+pt", lines[i + 1]):
            pts[match] = pts.get(match, 0) + int(lines[i + 1][:-2])
    roster = {name: {"pts": pts.get(name, 0), "fouls": None, "starting": None} for name in participants}
    return roster if roster else None


def collect_match_ids(page, path, title):
    """The results/fixture lists are virtualized; scroll repeatedly to force
    every row into the DOM and collect every /match/<id>/... link."""
    page.goto(f"{BASE}{path}?title={quote_plus(title)}&club_id={CLUB_ID}&season={SEASON}",
              wait_until="networkidle", timeout=45000)
    page.wait_for_timeout(1000)
    ids = []
    seen_heights = []
    for _ in range(40):
        hrefs = page.eval_on_selector_all(
            'a[href*="/match/"]', "els => els.map(e => e.getAttribute('href'))"
        )
        for h in hrefs:
            m = re.search(r"/match/(\d+)/", h)
            if m and m.group(1) not in ids:
                ids.append(m.group(1))
        height = page.evaluate("document.body.scrollHeight")
        seen_heights.append(height)
        page.mouse.wheel(0, 1200)
        page.wait_for_timeout(300)
        if len(seen_heights) > 6 and len(set(seen_heights[-6:])) == 1:
            break
    return ids


def scrape_team(page, team_id, team_title, display=None):
    """Scrapes everything render.py needs for one team and returns it as a
    dict (everything except generated_at/season, which are season-wide).
    team_title must be the exact string tulospalvelu.basket.fi itself uses
    for this team (its game listings, lineup tables, etc. all use it), so
    scraping and matching stay correct. display is an optional override for
    what the page shows people - the tab label, header, and "us" side of
    each game row - for a team whose site name would otherwise be
    confusing (e.g. ambiguous with another team already on this page)."""
    print(f"[{team_title}] Fetching player season totals…", file=sys.stderr)
    players_url = f"{BASE}/team/{team_id}/players?title={quote_plus(team_title)}&club_id={CLUB_ID}&season={SEASON}"
    season_totals = scrape_players_dom(page, players_url)
    known_names = set(season_totals.keys())
    subtitle = scrape_subtitle(page)

    print(f"[{team_title}] Fetching division standings…", file=sys.stderr)
    standings = scrape_standings(page, team_id, team_title)

    print(f"[{team_title}] Fetching results…", file=sys.stderr)
    results_text = goto_text(
        page, f"{BASE}/team/{team_id}/results?title={quote_plus(team_title)}&club_id={CLUB_ID}&season={SEASON}"
    )
    played = parse_results(norm_lines(results_text))

    print(f"[{team_title}] Fetching fixture…", file=sys.stderr)
    fixture_text = goto_text(
        page, f"{BASE}/team/{team_id}/fixture?title={quote_plus(team_title)}&club_id={CLUB_ID}&season={SEASON}"
    )
    upcoming = parse_fixture(norm_lines(fixture_text))

    print(f"[{team_title}] Collecting match ids from results list…", file=sys.stderr)
    match_ids = collect_match_ids(page, f"/team/{team_id}/results", team_title)
    print(f"  found {len(match_ids)} match ids", file=sys.stderr)

    boxscores = {}
    for mid in match_ids:
        try:
            rows = goto_lineups_dom(page, mid, team_title)
            if rows is None:
                print(f"  {mid}: lineups empty, falling back to /events", file=sys.stderr)
                ev_text = goto_text(page, f"{BASE}/match/{mid}/events", settle=800)
                roster = parse_events_fallback(ev_text, known_names)
            else:
                roster = {
                    r["name"]: {
                        "pts": r["pts"],
                        "fouls": r["fouls"],
                        "starting": r["starting"],
                    }
                    for r in rows
                }
            boxscores[mid] = roster or {}
        except Exception as e:
            print(f"  {mid}: FAILED ({e}) — keeping empty boxscore", file=sys.stderr)
            boxscores[mid] = {}
        time.sleep(0.3)

    return {
        "title": team_title,
        "display": display or team_title,
        "subtitle": subtitle,
        "season_totals": season_totals,
        "played": played,
        "upcoming": upcoming,
        "match_ids": match_ids,
        "boxscores": boxscores,
        "standings": standings,
    }


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 2000})

        teams_out = []
        for team in TEAMS:
            teams_out.append(scrape_team(page, team["id"], team["title"], team.get("display")))

        browser.close()

    data = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "season": SEASON,
        "teams": teams_out,
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {OUT}", file=sys.stderr)


if __name__ == "__main__":
    main()
