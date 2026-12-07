import hashlib
import json
import os
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytz
import requests
from icalendar import Calendar, Event

API_URL = "http://apis.juhe.cn/fapig/football/query"
API_KEY = os.environ["JUHE_API_KEY"]

LEAGUES = {
    "yingchao": "英超",
    "xijia": "西甲",
    "dejia": "德甲",
    "yijia": "意甲",
    "fajia": "法甲",
    "zhongchao": "中超",
}

PUBLIC_DIR = Path("public")
ICS_DIR = PUBLIC_DIR / "ics"
TZ = pytz.timezone("Asia/Shanghai")


def stable_uid(league: str, date: str, team1: str, team2: str) -> str:
    raw = f"juhe|{league}|{date}|{team1}|{team2}"
    return hashlib.md5(raw.encode()).hexdigest() + "@fixtures-ics"


def team_file_id(league: str, team: str) -> str:
    return hashlib.md5(f"{league}|{team}".encode()).hexdigest()


def build_event(match: dict, league: str) -> Event:
    dtstart = TZ.localize(
        datetime.strptime(f"{match['date']} {match['time_start']}", "%Y-%m-%d %H:%M")
    )
    finished = "完赛" in match.get("status_text", "") or match.get("status") == "3"

    ev = Event()
    ev.add("uid", stable_uid(league, match["date"], match["team1"], match["team2"]))
    ev.add("dtstart", dtstart)
    ev.add("dtend", dtstart + timedelta(hours=2))
    ev.add("location", match.get("location", ""))

    if finished:
        s1 = match.get("team1_score", "")
        s2 = match.get("team2_score", "")
        ev.add("summary", f"{match['team1']} {s1}-{s2} {match['team2']}")
        ev.add("description", f"{LEAGUES[league]} · 已完赛")
    else:
        ev.add("summary", f"{match['team1']} vs {match['team2']}")
        ev.add("description", f"{LEAGUES[league]} · {match.get('status_text', '未开赛')}")

    return ev


def main():
    if ICS_DIR.exists():
        shutil.rmtree(ICS_DIR)
    ICS_DIR.mkdir(parents=True, exist_ok=True)

    league_index = []

    for league_code, league_name in LEAGUES.items():
        resp = requests.get(
            API_URL,
            params={"key": API_KEY, "type": league_code},
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()

        if data.get("error_code") != 0:
            raise RuntimeError(f"{league_name} 接口返回错误：{data.get('reason')}")

        # ✅ 关键修正：字段名是 "matchs"（扁平列表），不是 "matches"
        matches_flat = data["result"]["matchs"]

        team_events: dict[str, list[Event]] = {}

        for match in matches_flat:
            # 防御性检查：确保必要的字段存在
            if not all(k in match for k in ("date", "time_start", "team1", "team2")):
                continue
            for team in (match["team1"], match["team2"]):
                team_events.setdefault(team, []).append(build_event(match, league_code))

        teams = []
        for team_name, events in sorted(team_events.items()):
            cal = Calendar()
            cal.add("prodid", "-//Fixtures ICS//CN")
            cal.add("version", "2.0")
            cal.add("x-wr-calname", f"{team_name} 赛程")
            cal.add("x-wr-timezone", "Asia/Shanghai")

            for ev in events:
                cal.add_component(ev)

            file_id = team_file_id(league_code, team_name)
            filename = f"{file_id}.ics"
            (ICS_DIR / filename).write_bytes(cal.to_ical())
            teams.append({"id": file_id, "name": team_name, "file": f"ics/{filename}"})

        league_index.append({"id": league_code, "name": league_name, "teams": teams})
        time.sleep(1)  # 避免请求过快，6 个联赛间隔 1 秒完全在免费额度内

    (PUBLIC_DIR / "teams.json").write_text(
        json.dumps({"leagues": league_index}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    template = Path("templates/index.html").read_text(encoding="utf-8")
    (PUBLIC_DIR / "index.html").write_text(template, encoding="utf-8")

    print(f"完成：{len(league_index)} 个联赛，"
          f"{sum(len(l['teams']) for l in league_index)} 支球队")


if __name__ == "__main__":
    main()