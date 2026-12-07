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


def build_event(match: dict, date_str: str, league: str) -> Event:
    # 拼接日期和时间并转为时区时间
    dtstart = TZ.localize(
        datetime.strptime(f"{date_str} {match['time_start']}", "%Y-%m-%d %H:%M")
    )
    
    # 状态判断："3" 代表完赛
    is_finished = match.get("status") == "3" or "完赛" in match.get("status_text", "")

    ev = Event()
    ev.add("uid", stable_uid(league, date_str, match["team1"], match["team2"]))
    ev.add("dtstart", dtstart)
    ev.add("dtend", dtstart + timedelta(hours=2))

    if is_finished:
        s1 = match.get("team1_score", "")
        s2 = match.get("team2_score", "")
        # 完赛显示比分，例如：尤文图斯 4-0 乌迪内斯
        ev.add("summary", f"{match['team1']} {s1}-{s2} {match['team2']}")
        ev.add("description", f"{LEAGUES[league]} · {match.get('match_stage', '')} · 已完赛")
    else:
        # 未开赛不显示比分
        ev.add("summary", f"{match['team1']} vs {match['team2']}")
        ev.add("description", f"{LEAGUES[league]} · {match.get('match_stage', '')} · 未开赛")

    return ev


def main():
    if ICS_DIR.exists():
        shutil.rmtree(ICS_DIR)
    ICS_DIR.mkdir(parents=True, exist_ok=True)

    league_index = []

    for league_code, league_name in LEAGUES.items():
        print(f"\n========== 开始处理 {league_name} ==========")
        resp = requests.get(
            API_URL,
            params={"key": API_KEY, "type": league_code},
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()

        if data.get("error_code") != 0:
            print(f"❌ {league_name} 接口返回错误：{data.get('reason')}")
            continue

        matchs = data.get("result", {}).get("matchs", [])
        print(f"✅ 成功获取 {len(matchs)} 个比赛日的数据")

        team_events: dict[str, list[Event]] = {}

        # ✅ 第一层循环：遍历比赛日
        for day_group in matchs:
            date_str = day_group.get("date")
            if not date_str:
                continue
            
            # ✅ 第二层循环：遍历当天的具体比赛
            for match in day_group.get("list", []):
                # 检查必要字段是否存在
                if not all(k in match for k in ("time_start", "team1", "team2")):
                    continue
                
                ev = build_event(match, date_str, league_code)
                
                # 为交战的双方都生成事件记录
                for team in (match["team1"], match["team2"]):
                    team_events.setdefault(team, []).append(ev)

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
        print(f"✅ {league_name} 处理完成，共生成 {len(teams)} 支球队的赛程。")
        
        time.sleep(1)  # 避免请求过快

    (PUBLIC_DIR / "teams.json").write_text(
        json.dumps({"leagues": league_index}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # template = Path("templates/index.html").read_text(encoding="utf-8")
    # (PUBLIC_DIR / "index.html").write_text(template, encoding="utf-8")

    for item in Path("templates").iterdir():
        if item.is_file():
            shutil.copy(item, PUBLIC_DIR / item.name)

    total_teams = sum(len(l['teams']) for l in league_index)
    print(f"\n🎉 全部完成：共 {len(league_index)} 个联赛，{total_teams} 支球队。")


if __name__ == "__main__":
    main()