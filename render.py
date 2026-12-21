#!/usr/bin/env python3
"""Builds index.html from data.json. Pure string templating, no deps.

data.json has one entry per team under "teams"; build_team() renders one
team's panel, and build() wraps every team's panel in a tabbed shell so a
single page can show Honka 3, Kelohalot-50, etc., each as its own tab.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).parent
DATA = json.loads((ROOT / "data.json").read_text(encoding="utf-8"))


def esc(s):
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def slugify(s):
    s = s.lower().strip()
    s = re.sub(r"[^a-z0-9äöå]+", "-", s)
    return s.strip("-") or "team"


def pick_next_game(upcoming):
    """Returns the first upcoming game that doesn't carry a note (e.g.
    "Ottelu siirtyy" - postponed, no confirmed new date), or None. Used so
    a stale postponed game that's still sitting first in the fixture list
    never gets shown as "next"."""
    candidates = [u for u in (upcoming or []) if not u.get("notes")]
    return candidates[0] if candidates else None


def canon_name(raw, known_names):
    """Lineup/boxscore pages sometimes show a fuller name (middle name
    included, e.g. 'Pitkänen Lauri Tapani') than the season players list
    ('Pitkänen Lauri'). Map the former onto the latter so stats join up."""
    if raw in known_names:
        return raw
    for k in known_names:
        if raw.startswith(k + " ") or k.startswith(raw + " "):
            return k
    return raw


def build_team(team):
    team_name = team["title"]  # the site's own name - only for matching raw game data
    display_name = team.get("display") or team_name  # what people see

    def is_this_team(name):
        return name == team_name

    def game_result(g):
        """Returns (team_pts, opp_pts, won, home) for a played game."""
        if is_this_team(g["teamA"]):
            return g["scoreA"], g["scoreB"], g["scoreA"] > g["scoreB"], True
        else:
            return g["scoreB"], g["scoreA"], g["scoreB"] > g["scoreA"], False

    played = team["played"]  # newest first
    match_ids = team["match_ids"]
    boxscores = team["boxscores"]
    season_totals = team["season_totals"]
    upcoming = team["upcoming"]

    linked = len(match_ids) == len(played)

    wins = losses = 0
    home_w = home_l = away_w = away_l = 0
    home_pf = home_pa = away_pf = away_pa = 0
    pf_total = pa_total = 0

    # per player: games played (derived), wins (derived), fouls (derived)
    derived_games = {}
    derived_wins = {}
    derived_fouls = {}
    derived_foul_games = {}
    derived_starts = {}
    derived_game_high = {}
    derived_points = {}
    known_names = set(season_totals.keys())

    game_blocks = []
    for i, g in enumerate(played):
        hp, op, won, home = game_result(g)
        pf_total += hp
        pa_total += op
        if won:
            wins += 1
        else:
            losses += 1
        if home:
            if won: home_w += 1
            else: home_l += 1
            home_pf += hp; home_pa += op
        else:
            if won: away_w += 1
            else: away_l += 1
            away_pf += hp; away_pa += op

        roster = {}
        if linked:
            mid = match_ids[i]
            roster = boxscores.get(mid, {}) or {}
        for raw_name, rdata in roster.items():
            name = canon_name(raw_name, known_names)
            derived_games[name] = derived_games.get(name, 0) + 1
            if won:
                derived_wins[name] = derived_wins.get(name, 0) + 1
            fouls = rdata.get("fouls")
            if fouls is not None:
                derived_fouls[name] = derived_fouls.get(name, 0) + fouls
                derived_foul_games[name] = derived_foul_games.get(name, 0) + 1
            if rdata.get("starting"):
                derived_starts[name] = derived_starts.get(name, 0) + 1
            pts_this_game = rdata.get("pts")
            if pts_this_game is not None:
                prev = derived_game_high.get(name)
                if prev is None or pts_this_game > prev:
                    derived_game_high[name] = pts_this_game
                derived_points[name] = derived_points.get(name, 0) + pts_this_game

        top3 = sorted(
            [(canon_name(n, known_names), r.get("pts") or 0) for n, r in roster.items()],
            key=lambda x: -x[1],
        )[:3]

        badge_cls = "W" if won else "L"
        badge_letter = "V" if won else "H"
        if is_this_team(g["teamA"]):
            teams_html = f'<span class="honka">{esc(display_name)}</span> – {esc(g["teamB"])}'
        else:
            teams_html = f'{esc(g["teamA"])} – <span class="honka">{esc(display_name)}</span>'
        score_html = f'{g["scoreA"]}–{g["scoreB"]}'

        if roster and any(v.get("pts") for v in roster.values()):
            scorers_html = "".join(
                f'<span><span class="sc-name">{esc(n)}</span> <span class="sc-pts">{p}</span></span>'
                for n, p in top3
            )
        elif roster:
            scorers_html = '<span class="none">Pelaajakohtaisia pisteitä ei kirjattu tähän otteluun</span>'
        else:
            scorers_html = '<span class="none">Kokoonpanoa ei saatavilla</span>'

        game_blocks.append(f'''    <div class="game-block">
      <div class="game">
        <div class="date">{esc(g["date"])}</div>
        <span class="badge {badge_cls}">{badge_letter}</span>
        <div class="teams">{teams_html}</div>
        <div class="score">{score_html}</div>
        <div class="loc">{esc((g.get("venue") or "").split(",")[0])}</div>
      </div>
      <div class="scorers">{scorers_html}</div>
    </div>''')

    # player table: prefer official season totals (games/points/fouls) from
    # /players, fall back to per-game derived numbers where a player is
    # missing a stat on that page
    rows = []
    for name, totals in season_totals.items():
        gp = totals["games"]
        pts = totals["points"]
        dgp = derived_games.get(name)
        # Some teams' /players season-totals page comes back all zeroes
        # (confirmed live for Kelohalot-55 - the site itself hadn't
        # aggregated that team's page yet, even though its one played
        # game's own boxscore had real per-player numbers). When the
        # official totals are empty but we have derived numbers from the
        # boxscores we did scrape, use those instead of dropping the
        # player from the table entirely.
        if gp <= 0 and dgp:
            gp = dgp
            pts = derived_points.get(name, 0)
        if gp <= 0:
            continue
        ppg = pts / gp
        dw = derived_wins.get(name, 0)
        wp = (dw / dgp * 100) if dgp else None
        fouls_total = totals.get("fouls")
        if fouls_total is not None and totals["games"] > 0:
            fpg = fouls_total / gp
        else:
            fgp = derived_foul_games.get(name)
            fouls_total = derived_fouls.get(name)
            fpg = (fouls_total / fgp) if fgp else None
        starts = derived_starts.get(name, 0)
        starts_pct = (starts / dgp * 100) if dgp else None
        game_high = derived_game_high.get(name)
        rows.append({
            "name": name, "gp": gp, "pts": pts, "ppg": ppg, "wp": wp,
            "fouls": fouls_total, "fpg": fpg, "starts": starts, "starts_pct": starts_pct,
            "game_high": game_high,
        })

    rows.sort(key=lambda r: -r["ppg"])

    player_rows_html = []
    for r in rows:
        wp_html = (
            f'<div class="wp-bar-wrap"><div class="wp-track">'
            f'<div class="wp-fill" style="width:{r["wp"]:.1f}%"></div></div>'
            f'<span class="wp-val">{r["wp"]:.1f}%</span></div>'
            if r["wp"] is not None else
            '<span class="wp-val" style="opacity:.4">–</span>'
        )
        fouls_cell = str(r["fouls"]) if r["fouls"] is not None else "–"
        fpg_cell = f'{r["fpg"]:.1f}' if r["fpg"] is not None else "–"
        fouls_sort = r["fouls"] if r["fouls"] is not None else -1
        fpg_sort = r["fpg"] if r["fpg"] is not None else -1
        starts_pct_sort = r["starts_pct"] if r["starts_pct"] is not None else -1
        starts_html = (
            f'<div class="wp-bar-wrap"><div class="wp-track">'
            f'<div class="wp-fill" style="width:{r["starts_pct"]:.1f}%"></div></div>'
            f'<span class="wp-val">{r["starts_pct"]:.1f}%</span></div>'
            if r["starts_pct"] is not None else
            '<span class="wp-val" style="opacity:.4">–</span>'
        )
        game_high_cell = str(r["game_high"]) if r["game_high"] is not None else "–"
        game_high_sort = r["game_high"] if r["game_high"] is not None else -1
        player_rows_html.append(f'''        <tr data-name="{esc(r["name"])}" data-gp="{r["gp"]}" data-pts="{r["pts"]}" data-ppg="{r["ppg"]:.1f}" data-high="{game_high_sort}" data-fouls="{fouls_sort}" data-fpg="{fpg_sort:.1f}" data-starts="{starts_pct_sort:.1f}" data-wp="{r["wp"] if r["wp"] is not None else -1:.1f}">
          <td class="rank-cell"></td>
          <td class="player-name">{esc(r["name"])}</td>
          <td class="num-cell">{r["gp"]}</td><td class="num-cell">{r["pts"]}</td><td class="num-cell ppg-cell">{r["ppg"]:.1f}</td>
          <td class="num-cell">{game_high_cell}</td>
          <td class="num-cell">{fouls_cell}</td><td class="num-cell">{fpg_cell}</td>
          <td class="num-cell">{starts_html}</td>
          <td class="num-cell">{wp_html}</td>
        </tr>''')

    # upcoming
    upcoming_html = []
    for u in upcoming:
        if is_this_team(u["teamA"]):
            opp_html = f'<span class="honka">{esc(display_name)}</span> – {esc(u["teamB"])}'
        else:
            opp_html = f'{esc(u["teamA"])} – <span class="honka">{esc(display_name)}</span>'
        note = f' <span class="postponed">({esc(u["notes"][0])})</span>' if u.get("notes") else ""
        upcoming_html.append(f'''    <div class="upcoming-item">
      <div class="when"><div class="d">{u["weekday"].capitalize()} {esc(u["date"])}</div><div class="t">{esc(u.get("time") or "")}</div></div>
      <div class="opp">{opp_html}{note}</div>
      <div class="venue">{esc(u.get("venue") or "")}</div>
    </div>''')

    record = f"{wins}–{losses}"
    diff = pf_total - pa_total
    diff_s = f"+{diff}" if diff >= 0 else str(diff)

    # last-5 streak (played is newest-first; show oldest-of-5 -> newest, left to right)
    last5 = played[:5][::-1]
    streak_html = "".join(
        f'<span class="{"W" if game_result(g)[2] else "L"}">{"V" if game_result(g)[2] else "H"}</span>'
        for g in last5
    )

    slug = slugify(display_name)
    games_card = (
        f'    <h2>Pelatut ottelut ({len(played)})</h2>\n' + "\n\n".join(game_blocks)
        if game_blocks else
        '    <h2>Pelatut ottelut (0)</h2>\n    <p style="color:var(--muted);">Ei vielä pelattuja otteluita.</p>'
    )
    upcoming_card = (
        "\n\n".join(upcoming_html)
        if upcoming_html else
        '    <p style="color:var(--muted);">Ei tulevia otteluita tiedossa.</p>'
    )

    # next game (featured box right under the header). Skip games with a
    # note (e.g. "Ottelu siirtyy" - postponed, no confirmed new date) so
    # this shows the actual next game to be played, not a stale postponed
    # one that's merely still sitting first in the fixture list.
    nxt = pick_next_game(upcoming)
    if nxt:
        if is_this_team(nxt["teamA"]):
            next_opp_html = f'<span class="honka">{esc(display_name)}</span> – {esc(nxt["teamB"])}'
        else:
            next_opp_html = f'{esc(nxt["teamA"])} – <span class="honka">{esc(display_name)}</span>'
        next_note = f' <span class="postponed">({esc(nxt["notes"][0])})</span>' if nxt.get("notes") else ""
        next_game_card = f'''    <div class="next-game">
      <div class="next-game-when">
        <div class="next-game-date">{nxt["weekday"].capitalize()} {esc(nxt["date"])}</div>
        <div class="next-game-time">{esc(nxt.get("time") or "")}</div>
      </div>
      <div class="next-game-opp">{next_opp_html}{next_note}</div>
      <div class="next-game-venue">{esc(nxt.get("venue") or "")}</div>
    </div>'''
    else:
        next_game_card = '    <p style="color:var(--muted);">Ei tulevia otteluita tiedossa.</p>'

    return PANEL_TEMPLATE.format(
        slug=slug,
        team=esc(display_name),
        subtitle=esc(team.get("subtitle") or ""),
        season=DATA["season"],
        record=record,
        pf=pf_total, pa=pa_total, diff=diff_s,
        home_record=f"{home_w}–{home_l}", home_score=f"{home_pf}–{home_pa}", home_n=home_w + home_l,
        away_record=f"{away_w}–{away_l}", away_score=f"{away_pf}–{away_pa}", away_n=away_w + away_l,
        games_card=games_card,
        player_rows_html="\n".join(player_rows_html),
        upcoming_card=upcoming_card,
        next_game_card=next_game_card,
        streak_html=streak_html,
    )


def build_overview(teams):
    """One compact block per team: its division's full standings table
    (every team in that league, own row highlighted) plus this team's own
    next game. Feeds the "KAIKKI" summary tab."""
    blocks = []
    for team in teams:
        team_name = team["title"]
        display_name = team.get("display") or team_name
        subtitle = team.get("subtitle") or ""
        slug = slugify(display_name)  # must match the slug build() gives this team's own tab

        nxt = pick_next_game(team.get("upcoming"))
        if nxt:
            if nxt["teamA"] == team_name:
                opp_html = f'{esc(nxt["teamB"])} <span class="loc-tag">(koti)</span>'
            else:
                opp_html = f'{esc(nxt["teamA"])} <span class="loc-tag">(vieras)</span>'
            when = f'{nxt["weekday"].capitalize()} {esc(nxt["date"])}'
            if nxt.get("time"):
                when += f' klo {esc(nxt["time"])}'
            next_html = f'''    <div class="ov-next">
      <span class="lbl">Seuraava</span>
      <span class="opp">{opp_html}</span>
      <span class="when">{when}</span>
      <span class="venue">{esc(nxt.get("venue") or "")}</span>
    </div>'''
        else:
            next_html = ('    <div class="ov-next" style="opacity:.7;">'
                         '<span class="lbl">Seuraava</span><span>Ei tulevia otteluita tiedossa.</span></div>')

        standings = team.get("standings") or []
        rows_html = []
        for r in standings:
            own = r.get("team") == team_name
            last5_html = "".join(
                f'<span class="{"W" if ch == "V" else "L"}">{esc(ch)}</span>'
                for ch in (r.get("last5") or "")
            )
            rows_html.append(
                f'        <tr{" class=\"own-row\"" if own else ""}>'
                f'<td>{esc(r.get("rank") or "")}</td>'
                f'<td>{esc(r.get("team") or "")}</td>'
                f'<td class="num">{esc(r.get("played") or "")}</td>'
                f'<td class="num">{esc(r.get("wins") or "")}</td>'
                f'<td class="num">{esc(r.get("losses") or "")}</td>'
                f'<td class="num">{esc(r.get("scores") or "")}</td>'
                f'<td class="num">{esc(r.get("points") or "")}</td>'
                f'<td><div class="mini5">{last5_html}</div></td>'
                f'</tr>'
            )
        if rows_html:
            table_html = f'''    <table class="standings-table">
      <thead>
        <tr><th>#</th><th>Joukkue</th><th>O</th><th>V</th><th>T</th><th>Pisteet</th><th>P</th><th>5 viim</th></tr>
      </thead>
      <tbody>
{chr(10).join(rows_html)}
      </tbody>
    </table>'''
        else:
            table_html = '    <p style="color:var(--muted);">Sarjataulukkoa ei saatavilla.</p>'

        blocks.append(f'''  <div class="card ov-block">
    <div class="ov-head">
      <h3>{esc(display_name)}</h3>
      <div class="ov-subtitle">{esc(subtitle)}</div>
      <button class="tilastot-btn" data-target="{slug}">Tilastot</button>
    </div>
{next_html}
{table_html}
  </div>''')
    return "\n\n".join(blocks)


def build_overview_panel(teams, season):
    return f'''  <header>
    <h1>Kelohalot sarjataulukot ja tilastot</h1>
    <p>Yhteenveto jokaisesta sarjasta · Kausi {season}</p>
  </header>

{build_overview(teams)}'''


def build():
    teams = DATA["teams"]
    panels = []
    tabs_nav = []

    tabs_nav.append('<button class="team-tab active" data-team="kaikki">KAIKKI</button>')
    panels.append(
        f'<div class="team-panel" data-team="kaikki" style="display:block">\n'
        f'{build_overview_panel(teams, DATA["season"])}\n</div>'
    )

    for team in teams:
        display_name = team.get("display") or team["title"]
        slug = slugify(display_name)
        tabs_nav.append(f'<button class="team-tab" data-team="{slug}">{esc(display_name)}</button>')
        panels.append(f'<div class="team-panel" data-team="{slug}" style="display:none">\n{build_team(team)}\n</div>')

    team_names = " · ".join((t.get("display") or t["title"]) for t in teams)
    html = SHELL_TEMPLATE.format(
        tabs_nav="\n    ".join(tabs_nav),
        panels="\n\n  ".join(panels),
        season=DATA["season"],
        team_names=esc(team_names),
        generated_at=DATA["generated_at"],
    )
    (ROOT / "index.html").write_text(html, encoding="utf-8")
    print("Wrote index.html")


PANEL_TEMPLATE = """  <header>
    <h1>{team}</h1>
    <p>{subtitle} · Kausi {season}</p>
    <div class="standing">
      <div class="stat"><div class="num">{record}</div><div class="lbl">Voitot–Tappiot</div></div>
      <div class="stat"><div class="num">{pf}–{pa}</div><div class="lbl">Koripisteet</div></div>
      <div class="stat"><div class="num">{diff}</div><div class="lbl">Ero</div></div>
    </div>
    <div class="streak" title="5 viimeisintä ottelua, vanhin vasemmalla">{streak_html}</div>
  </header>

  <div class="card next-game-card">
    <h2>Seuraava peli</h2>
{next_game_card}
  </div>

  <div class="split-row">
    <div class="card">
      <h2>Kotiottelut</h2>
      <div class="splitbig">{home_record}</div>
      <div class="splitsub">{home_score} ({home_n} ottelua)</div>
    </div>
    <div class="card">
      <h2>Vierasottelut</h2>
      <div class="splitbig">{away_record}</div>
      <div class="splitsub">{away_score} ({away_n} ottelua)</div>
    </div>
  </div>

  <div class="card">
{games_card}
  </div>

  <div class="card">
    <h2>Pelaajatilastot <span style="opacity:.6;">· klikkaa saraketta sortataksesi</span></h2>
    <table class="stats-table" id="stats-table-{slug}">
      <thead>
        <tr>
          <th class="rank-cell">#</th>
          <th class="sortable" data-key="name" data-type="str">Pelaaja<span class="arrow">▲▼</span></th>
          <th class="sortable num-cell" data-key="gp" data-type="num">Ott.<span class="arrow">▲▼</span></th>
          <th class="sortable num-cell" data-key="pts" data-type="num">Pist.<span class="arrow">▲▼</span></th>
          <th class="sortable num-cell active" data-key="ppg" data-type="num" data-dir="desc">Piste-ka<span class="arrow">▲▼</span></th>
          <th class="sortable num-cell" data-key="high" data-type="num">Game-high<span class="arrow">▲▼</span></th>
          <th class="sortable num-cell" data-key="fouls" data-type="num">Virheet<span class="arrow">▲▼</span></th>
          <th class="sortable num-cell" data-key="fpg" data-type="num">Virhe-ka<span class="arrow">▲▼</span></th>
          <th class="sortable num-cell" data-key="starts" data-type="num">Aloitusviisikko-%<span class="arrow">▲▼</span></th>
          <th class="sortable num-cell" data-key="wp" data-type="num">Voitto-%<span class="arrow">▲▼</span></th>
        </tr>
      </thead>
      <tbody>
{player_rows_html}
      </tbody>
    </table>
  </div>

  <div class="card">
    <h2>Seuraavat ottelut</h2>
{upcoming_card}
  </div>"""


SHELL_TEMPLATE = """<!DOCTYPE html>
<html lang="fi">
<head>
<meta charset="UTF-8">
<meta name="robots" content="noindex, nofollow, noarchive, nosnippet">
<title>SISÄINEN KÄYTTÖ SALLITTU – Kelohalot - kausiyhteenveto - kaikki</title>
<style>
  :root{{
    --bg:#336666;
    --bg-grad: radial-gradient(1200px 600px at 10% -10%, rgba(59,130,246,.16), transparent 60%),
               radial-gradient(1000px 500px at 110% 10%, rgba(168,85,247,.1), transparent 55%),
               linear-gradient(160deg, #142626 0%, #1f3d3d 32%, #336666 68%, #152828 100%);
    --card:#121829;
    --card-border: rgba(255,255,255,.06);
    --win:#22c55e;
    --loss:#f43f5e;
    --text:#e6e9f2;
    --muted:#8891a7;
    --border: rgba(255,255,255,.08);
  }}
  *{{box-sizing:border-box;}}
  body{{
    margin:0;
    font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
    background:var(--bg-grad);
    color:var(--text);
    padding:24px 16px 48px;
    min-height:100%;
  }}
  .wrap{{max-width:900px;margin:0 auto;}}
  .internal-banner{{
    background:linear-gradient(135deg, rgba(244,63,94,.22), rgba(249,115,22,.16));
    border:1px solid rgba(244,63,94,.45);
    color:#ffd9df;
    border-radius:10px;
    padding:9px 16px;
    margin-bottom:16px;
    font-size:12px;
    font-weight:800;
    letter-spacing:.06em;
    text-transform:uppercase;
    text-align:center;
  }}
  .team-tabs{{display:flex;gap:10px;margin-bottom:18px;flex-wrap:wrap;}}
  .team-tab{{
    font:inherit;cursor:pointer;color:var(--text);background:rgba(255,255,255,.04);
    border:1px solid rgba(255,255,255,.14);border-radius:10px;padding:11px 20px;
    font-weight:800;font-size:14px;letter-spacing:.01em;
    transition:color .15s,border-color .15s,background .15s,transform .1s,box-shadow .15s;
    box-shadow:0 2px 8px -4px rgba(0,0,0,.6);
  }}
  .team-tab:hover{{color:#fff;border-color:rgba(255,255,255,.3);background:rgba(255,255,255,.08);transform:translateY(-1px);}}
  .team-tab.active{{
    color:#fff;border-color:rgba(205,215,255,.7);
    background:linear-gradient(135deg, rgba(59,130,246,.55), rgba(139,92,246,.45));
    box-shadow:0 4px 16px -4px rgba(99,102,241,.6);
  }}
  header{{
    position:relative; overflow:hidden;
    background:linear-gradient(135deg, rgba(59,130,246,.18), rgba(139,92,246,.14));
    border:1px solid var(--card-border);
    border-radius:20px;
    padding:30px 28px 26px;
    margin-bottom:20px;
    backdrop-filter:blur(6px);
  }}
  header::before{{
    content:""; position:absolute; inset:0;
    background:radial-gradient(400px 200px at 90% -20%, rgba(139,92,246,.35), transparent 70%);
    pointer-events:none;
  }}
  header h1{{
    margin:0 0 4px; font-size:30px; font-weight:800; letter-spacing:-.02em;
    background:linear-gradient(135deg,#fff,#b9c6ff);
    -webkit-background-clip:text; background-clip:text; color:transparent;
  }}
  header p{{margin:0;color:var(--muted);font-size:14px;}}
  .standing{{display:flex; gap:28px; margin-top:20px; flex-wrap:wrap; position:relative;}}
  .standing .stat{{min-width:76px;}}
  .standing .stat .num{{font-size:22px;font-weight:700;letter-spacing:-.01em;}}
  .standing .stat .lbl{{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.06em;margin-top:2px;}}
  .streak{{display:flex;gap:5px;margin-top:18px;position:relative;}}
  .streak span{{
    width:22px;height:22px;border-radius:6px;
    display:flex;align-items:center;justify-content:center;
    font-size:10px;font-weight:800;color:white;
  }}
  .streak span.W{{background:linear-gradient(135deg,#22c55e,#16a34a);}}
  .streak span.L{{background:linear-gradient(135deg,#f43f5e,#be123c);}}
  .card{{
    background:var(--card); border:1px solid var(--card-border); border-radius:16px;
    padding:20px 22px; margin-bottom:18px; box-shadow:0 10px 30px -15px rgba(0,0,0,.5);
  }}
  .card h2{{margin:0 0 14px;font-size:13px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);font-weight:700;}}
  .split-row{{display:flex;gap:16px;flex-wrap:wrap;margin-bottom:18px;}}
  .split-row .card{{flex:1;min-width:200px;margin-bottom:0;}}
  .splitbig{{font-size:28px;font-weight:800;letter-spacing:-.02em;}}
  .splitsub{{font-size:13px;color:var(--muted);margin-top:4px;}}
  table{{width:100%;border-collapse:collapse;font-size:14px;}}
  th{{
    text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:.04em;
    color:var(--muted);padding:8px 8px;border-bottom:1px solid var(--border);font-weight:600;
  }}
  th.sortable{{cursor:pointer;user-select:none;-webkit-user-select:none;transition:color .15s;}}
  th.sortable:hover{{color:var(--text);}}
  th.sortable.active{{color:#cdd7ff;}}
  th.sortable .arrow{{display:inline-block;margin-left:4px;font-size:9px;opacity:.35;}}
  th.sortable.active .arrow{{opacity:1;}}
  td{{padding:10px 8px;border-bottom:1px solid var(--border);vertical-align:middle;}}
  tr:last-child td{{border-bottom:none;}}
  tbody tr{{transition:background .15s;}}
  tbody tr:hover{{background:rgba(255,255,255,.03);}}
  .num-cell{{text-align:right;font-variant-numeric:tabular-nums;}}
  .rank-cell{{color:var(--muted);font-size:12px;width:24px;}}
  .player-name{{font-weight:600;}}
  .ppg-cell{{font-weight:700;color:#cdd7ff;}}
  .wp-bar-wrap{{display:flex;align-items:center;gap:8px;justify-content:flex-end;}}
  .wp-track{{width:56px;height:6px;border-radius:4px;background:rgba(255,255,255,.08);overflow:hidden;flex-shrink:0;}}
  .wp-fill{{height:100%;border-radius:4px;background:linear-gradient(90deg,#22c55e,#4ade80);}}
  .wp-val{{font-variant-numeric:tabular-nums;font-weight:600;font-size:13px;width:40px;text-align:right;}}
  .game-block{{padding:11px 0;border-bottom:1px solid var(--border);}}
  .game-block:last-child{{border-bottom:none;}}
  .game{{display:flex;align-items:center;gap:12px;}}
  .game .date{{width:64px;font-size:12px;color:var(--muted);flex-shrink:0;}}
  .game .teams{{flex:1;font-size:14px;color:var(--text);}}
  .game .teams .honka{{font-weight:700;color:#cdd7ff;}}
  .game .score{{font-weight:700;font-variant-numeric:tabular-nums;width:66px;text-align:center;flex-shrink:0;}}
  .badge{{
    display:inline-flex;align-items:center;justify-content:center;width:24px;height:24px;
    border-radius:7px;font-size:12px;font-weight:800;color:white;flex-shrink:0;
  }}
  .badge.W{{background:linear-gradient(135deg,#22c55e,#16a34a);}}
  .badge.L{{background:linear-gradient(135deg,#f43f5e,#be123c);}}
  .loc{{font-size:11px;color:var(--muted);width:66px;text-align:right;flex-shrink:0;}}
  .scorers{{margin-top:7px;padding-left:36px;font-size:12px;color:var(--muted);display:flex;gap:16px;flex-wrap:wrap;}}
  .scorers .sc-name{{color:#cdd7ff;font-weight:600;}}
  .scorers .sc-pts{{color:var(--muted);}}
  .scorers .none{{font-style:italic;opacity:.7;}}
  .upcoming-item{{display:flex;align-items:center;gap:14px;padding:13px 0;border-bottom:1px solid var(--border);}}
  .upcoming-item:last-child{{border-bottom:none;}}
  .upcoming-item .when{{width:150px;flex-shrink:0;}}
  .upcoming-item .when .d{{font-weight:700;font-size:14px;}}
  .upcoming-item .when .t{{font-size:12px;color:var(--muted);}}
  .upcoming-item .opp{{flex:1;font-size:14px;}}
  .upcoming-item .venue{{font-size:12px;color:var(--muted);text-align:right;max-width:180px;}}
  .postponed{{color:var(--loss);font-size:12px;font-weight:700;}}
  .next-game-card{{
    background:linear-gradient(135deg, rgba(34,197,94,.14), rgba(59,130,246,.1));
    border-color:rgba(34,197,94,.3);
  }}
  .next-game{{display:flex;align-items:center;gap:18px;flex-wrap:wrap;}}
  .next-game-when{{min-width:120px;}}
  .next-game-date{{font-weight:800;font-size:18px;}}
  .next-game-time{{font-size:13px;color:var(--muted);margin-top:2px;}}
  .next-game-opp{{flex:1;min-width:160px;font-size:17px;font-weight:700;}}
  .next-game-venue{{font-size:13px;color:var(--muted);text-align:right;max-width:220px;}}
  .ov-head{{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px;}}
  .ov-head h3{{margin:0;font-size:19px;font-weight:800;letter-spacing:-.01em;}}
  .ov-head .ov-subtitle{{font-size:12px;color:var(--muted);flex:1;}}
  .tilastot-btn{{
    font:inherit;cursor:pointer;border:none;border-radius:999px;
    padding:8px 18px;font-size:12px;font-weight:800;letter-spacing:.06em;
    text-transform:uppercase;color:#fff;
    background:linear-gradient(135deg,#f97316,#ec4899,#8b5cf6);
    background-size:160% 160%;background-position:0% 50%;
    box-shadow:0 4px 14px -4px rgba(236,72,153,.55);
    transition:transform .12s,box-shadow .15s,background-position .3s;
  }}
  .tilastot-btn:hover{{transform:translateY(-1px);box-shadow:0 6px 18px -4px rgba(236,72,153,.7);background-position:100% 50%;}}
  .tilastot-btn:active{{transform:translateY(0);}}
  .ov-next{{
    display:flex;align-items:center;gap:14px;flex-wrap:wrap;
    background:linear-gradient(135deg, rgba(34,197,94,.14), rgba(59,130,246,.1));
    border:1px solid rgba(34,197,94,.3);border-radius:12px;
    padding:11px 16px;margin-bottom:14px;font-size:13px;
  }}
  .ov-next .lbl{{font-size:10px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);font-weight:700;}}
  .ov-next .opp{{font-weight:700;}}
  .ov-next .venue{{color:var(--muted);margin-left:auto;}}
  .loc-tag{{color:var(--muted);font-weight:400;font-size:12px;}}
  table.standings-table{{width:100%;border-collapse:collapse;font-size:13px;}}
  table.standings-table th{{
    text-align:left;font-size:10px;text-transform:uppercase;letter-spacing:.04em;
    color:var(--muted);padding:6px 8px;border-bottom:1px solid var(--border);font-weight:700;
  }}
  table.standings-table td{{padding:6px 8px;border-bottom:1px solid var(--border);}}
  table.standings-table tr:last-child td{{border-bottom:none;}}
  table.standings-table td.num{{text-align:right;}}
  table.standings-table tr.own-row{{background:rgba(59,130,246,.14);}}
  table.standings-table tr.own-row td{{font-weight:800;color:#cdd7ff;}}
  .mini5{{display:flex;gap:3px;}}
  .mini5 span{{
    width:16px;height:16px;border-radius:4px;
    display:flex;align-items:center;justify-content:center;
    font-size:9px;font-weight:800;color:white;
  }}
  .mini5 span.W{{background:linear-gradient(135deg,#22c55e,#16a34a);}}
  .mini5 span.L{{background:linear-gradient(135deg,#f43f5e,#be123c);}}
  footer{{text-align:center;color:var(--muted);font-size:12px;margin-top:20px;}}
  @media (max-width:480px){{
    .loc{{display:none;}}
    .game .date{{width:52px;}}
    .wp-track{{width:40px;}}
  }}
</style>
</head>
<body>
<div class="wrap">

  <div class="internal-banner">Sisäinen käyttö sallittu – ei julkinen</div>

  <div class="team-tabs">
    {tabs_nav}
  </div>

  {panels}

  <footer>Lähde: tulospalvelu.basket.fi · {team_names}, kausi {season} · Voitto-% laskettu kunkin pelaajan pelaamista otteluista, kun kokoonpanotieto on saatavilla · Päivittyy automaattisesti pelin jälkeisenä iltana · Päivitetty {generated_at}</footer>
</div>

<script>
(function(){{
  var tabs = Array.prototype.slice.call(document.querySelectorAll('.team-tab'));
  var panels = Array.prototype.slice.call(document.querySelectorAll('.team-panel'));

  function goToTab(target){{
    tabs.forEach(function(t){{ t.classList.toggle('active', t.getAttribute('data-team') === target); }});
    panels.forEach(function(p){{ p.style.display = (p.getAttribute('data-team') === target) ? 'block' : 'none'; }});
    window.scrollTo({{top: 0, behavior: 'smooth'}});
  }}

  tabs.forEach(function(tab){{
    tab.addEventListener('click', function(){{
      goToTab(tab.getAttribute('data-team'));
    }});
  }});

  Array.prototype.slice.call(document.querySelectorAll('.tilastot-btn')).forEach(function(btn){{
    btn.addEventListener('click', function(){{
      goToTab(btn.getAttribute('data-target'));
    }});
  }});

  Array.prototype.slice.call(document.querySelectorAll('table.stats-table')).forEach(function(table){{
  var tbody = table.querySelector('tbody');
  var ths = Array.prototype.slice.call(table.querySelectorAll('th.sortable'));

  function renumber(){{
    var rows = Array.prototype.slice.call(tbody.querySelectorAll('tr'));
    rows.forEach(function(row, i){{ row.querySelector('.rank-cell').textContent = i + 1; }});
  }}

  function sortBy(key, type, dir){{
    var rows = Array.prototype.slice.call(tbody.querySelectorAll('tr'));
    rows.sort(function(a, b){{
      var av = a.getAttribute('data-' + key);
      var bv = b.getAttribute('data-' + key);
      if(type === 'num'){{
        av = parseFloat(av); bv = parseFloat(bv);
        return dir === 'asc' ? av - bv : bv - av;
      }} else {{
        av = av.toLowerCase(); bv = bv.toLowerCase();
        if(av < bv) return dir === 'asc' ? -1 : 1;
        if(av > bv) return dir === 'asc' ? 1 : -1;
        return 0;
      }}
    }});
    rows.forEach(function(row){{ tbody.appendChild(row); }});
    renumber();
  }}

  ths.forEach(function(th){{
    th.addEventListener('click', function(){{
      var key = th.getAttribute('data-key');
      var type = th.getAttribute('data-type');
      var curDir = th.getAttribute('data-dir');
      var newDir = curDir === 'desc' ? 'asc' : 'desc';
      ths.forEach(function(t){{ t.classList.remove('active'); t.removeAttribute('data-dir'); }});
      th.classList.add('active');
      th.setAttribute('data-dir', newDir);
      sortBy(key, type, newDir);
    }});
  }});

  renumber();
  }});
}})();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    build()
