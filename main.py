import hashlib
import json
import os
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from icalendar import Calendar, Event

API_BASE = "https://api.goal-api.com/v1"
API_KEY = os.environ["GOAL_API_KEY"]

# 你确认的真实联赛 ID
LEAGUES = {
    "cmr77dvkr005nrx06lp7rvp49": "英超",
    "cmr77dvnt006nrx063v3w622e": "西甲",
    "cmr77dvgm0002rx06rt2uqxii": "德甲",
    "cmr77dvpd006yrx06zig7907g": "意甲",
    "cmr77dvqg007crx06q1kaceyo": "法甲",
    "cmr77dvlv0067rx06potai161": "中超",
}

PUBLIC_DIR = Path("public")
ICS_DIR = PUBLIC_DIR / "ics"


def team_file_id(league_id: str, team_name: str) -> str:
    """生成稳定的文件名 MD5，避免中文字符和特殊字符"""
    return hashlib.md5(f"{league_id}|{team_name}".encode()).hexdigest()


def build_event(match: dict, league_name: str) -> Event:
    """将 Goal API 的 JSON 数据转换为 ICS Event 对象"""
    # Goal API 提供标准的 UTC 时间，如 "2026-11-30T19:45:00.000Z"
    dtstart = datetime.fromisoformat(match["kickoffUtc"].replace("Z", "+00:00"))
    
    # 状态判断
    is_finished = match.get("matchStatus") == "FINISHED"

    ev = Event()
    # 使用 Goal API 唯一的比赛 ID 作为 UID，保证日历同步的稳定性
    ev.add("uid", match["id"] + "@goal-api")
    ev.add("dtstart", dtstart)
    ev.add("dtend", dtstart + timedelta(hours=2))
    
    stadium = match.get("matchStadium", "")
    if stadium:
        ev.add("location", stadium)

    home_team = match["homeTeamName"]
    away_team = match["awayTeamName"]

    if is_finished:
        s1 = match.get("homeTeamScore", "")
        s2 = match.get("awayTeamScore", "")
        ev.add("summary", f"{home_team} {s1}-{s2} {away_team}")
        ev.add("description", f"{league_name} · 已完赛")
    else:
        ev.add("summary", f"{home_team} vs {away_team}")
        round_info = f"第 {match.get('matchRound')} 轮 · " if match.get('matchRound') else ""
        ev.add("description", f"{league_name} · {round_info}未开赛")

    return ev


def main():
    # 清理旧的 ICS 目录
    if ICS_DIR.exists():
        shutil.rmtree(ICS_DIR)
    ICS_DIR.mkdir(parents=True, exist_ok=True)

    league_index = []

    # 配置查询时间范围：过去 7 天到未来 30 天
    now_utc = datetime.now(timezone.utc)
    date_from = (now_utc - timedelta(days=7)).strftime("%Y-%m-%d")
    date_to = (now_utc + timedelta(days=30)).strftime("%Y-%m-%d")

    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json"
    }

    for league_id, league_name in LEAGUES.items():
        print(f"\n========== 开始处理 {league_name} ==========")
        print(f"时间范围: {date_from} 至 {date_to}")
        
        matches_flat = []
        offset = 0
        
        # 完整遍历所有分页
        while True:
            url = f"{API_BASE}/leagues/{league_id}/fixtures"
            params = {
                "from": date_from,
                "to": date_to,
                "offset": offset,
                "limit": 100  # 每次拉取 100 条
            }
            
            try:
                resp = requests.get(url, headers=headers, params=params, timeout=30)
                resp.raise_for_status()
                data = resp.json()
            except Exception as e:
                print(f"❌ {league_name} 请求失败: {e}")
                break
                
            if not data.get("success"):
                print(f"❌ {league_name} 接口返回错误: {data}")
                break
                
            batch_matches = data.get("data", [])
            matches_flat.extend(batch_matches)
            
            pagination = data.get("pagination", {})
            has_more = pagination.get("hasMore", False)
            
            print(f"  -> 已拉取 {len(batch_matches)} 场 (当前总进度: {offset + len(batch_matches)} / {pagination.get('total', '?')})")
            
            if has_more:
                offset += 100
                time.sleep(1)  # 避免请求过快触发限流
            else:
                break
                
        print(f"✅ {league_name} 数据拉取完毕，共 {len(matches_flat)} 场比赛")

        team_events: dict[str, list[Event]] = {}

        # 按球队分组比赛
        for match in matches_flat:
            try:
                ev = build_event(match, league_name)
            except Exception as e:
                print(f"⚠️ 解析比赛数据失败，跳过: {match.get('id')}, 错误: {e}")
                continue
                
            home = match.get("homeTeamName")
            away = match.get("awayTeamName")
            
            if home:
                team_events.setdefault(home, []).append(ev)
            if away:
                team_events.setdefault(away, []).append(ev)

        # 生成每支球队的 ICS 文件
        teams = []
        for team_name, events in sorted(team_events.items()):
            cal = Calendar()
            cal.add("prodid", "-//Goal API Fixtures//CN")
            cal.add("version", "2.0")
            cal.add("x-wr-calname", f"{team_name} 赛程")
            cal.add("x-wr-timezone", "Asia/Shanghai")

            # 按时间排序，避免日历里顺序错乱
            events.sort(key=lambda e: e['dtstart'].dt)
            for ev in events:
                cal.add_component(ev)

            file_id = team_file_id(league_id, team_name)
            filename = f"{file_id}.ics"
            (ICS_DIR / filename).write_bytes(cal.to_ical())
            teams.append({"id": file_id, "name": team_name, "file": f"ics/{filename}"})

        league_index.append({"id": league_id, "name": league_name, "teams": teams})
        print(f"✅ {league_name} 处理完成，共生成 {len(teams)} 支球队的日历。")

    # 写入前端需要的 teams.json
    (PUBLIC_DIR / "teams.json").write_text(
        json.dumps({"leagues": league_index}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 复制前端页面
    template_path = Path("templates/index.html")
    if template_path.exists():
        shutil.copy(template_path, PUBLIC_DIR / "index.html")
    else:
        print("⚠️ 找不到 templates/index.html，跳过复制。")

    total_teams = sum(len(l['teams']) for l in league_index)
    print(f"\n🎉 全部完成：共 {len(league_index)} 个联赛，{total_teams} 支球队。")


if __name__ == "__main__":
    main()
