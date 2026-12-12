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

# 你确认的真实联赛 ID（已修正中超 ID）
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


def team_file_id(team_id: str) -> str:
    """使用 Goal API 的球队 ID 生成稳定短哈希，作为文件名"""
    return hashlib.md5(team_id.encode()).hexdigest()


def fetch_api(endpoint: str, params: dict = None) -> dict:
    """封装 API 请求，带日志输出和异常处理"""
    headers = {"Authorization": f"Bearer {API_KEY}"}
    url = f"{API_BASE}{endpoint}"
    try:
        resp = requests.get(url, headers=headers, params=params, timeout=30)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print(f"❌ API 请求失败: {endpoint} | 错误: {e}")
        return None


def main():
    # 清理旧的 ICS 目录
    if ICS_DIR.exists():
        shutil.rmtree(ICS_DIR)
    ICS_DIR.mkdir(parents=True, exist_ok=True)

    # 时间范围：前 120 天到后 120 天，足以覆盖当前赛季
    now_utc = datetime.now(timezone.utc)
    date_from = (now_utc - timedelta(days=120)).strftime("%Y-%m-%d")
    date_to = (now_utc + timedelta(days=120)).strftime("%Y-%m-%d")
    print(f"📅 数据时间范围: {date_from} 至 {date_to}\n")

    league_index = []

    for league_id, league_name in LEAGUES.items():
        print(f"========== 正在处理联赛: {league_name} ==========")
        
        # 1. 获取联赛下的球队列表
        data = fetch_api(f"/leagues/{league_id}/teams")
        if not data or not data.get("success"):
            print(f"❌ 获取 [{league_name}] 球队列表失败，跳过该联赛。\n")
            continue
            
        teams_data = data.get("data", [])
        print(f"✅ [{league_name}] 成功获取 {len(teams_data)} 支球队，开始逐队拉取赛程...")

        league_teams_json = []

        for team in teams_data:
            team_id = team["id"]
            team_name = team["name"]
            file_id = team_file_id(team_id)
            
            print(f"  ⏳ 正在拉取 [{team_name}] 的赛程...")
            
            # 2. 获取球队赛程 (支持分页)
            matches = []
            offset = 0
            while True:
                params = {
                    "from": date_from,
                    "to": date_to,
                    "offset": offset,
                    "limit": 100
                }
                match_data = fetch_api(f"/teams/{team_id}/fixtures", params)
                if not match_data or not match_data.get("success"):
                    break
                    
                batch = match_data.get("data", [])
                matches.extend(batch)
                
                pagination = match_data.get("pagination", {})
                if pagination.get("hasMore"):
                    offset += 100
                    time.sleep(0.5)  # 控制频率，防止限流
                else:
                    break

            if not matches:
                print(f"  ⚠️ [{team_name}] 在此时间段内没有比赛数据。")
                continue
                
            print(f"  ✅ [{team_name}] 获取到 {len(matches)} 场比赛，开始生成数据文件...")

            # 3. 生成 ICS 文件
            cal = Calendar()
            cal.add("prodid", "-//Goal API Team Fixtures//CN")
            cal.add("version", "2.0")
            cal.add("x-wr-calname", f"{team_name} 赛程")
            cal.add("x-wr-timezone", "Asia/Shanghai")

            # --- 暂时注释掉 TXT 生成逻辑 ---
            # txt_lines = [f"# {team_name} 赛程数据 ({date_from} 至 {date_to})\n"]
            # txt_lines.append(f"{'比赛时间 (UTC)':<20} | {'对阵双方及比分':<35} | {'状态':<6} | {'赛事名称':<20} | {'场地'}")
            # txt_lines.append("-" * 120)
            # -----------------------------

            # 按时间排序
            matches.sort(key=lambda x: x.get("kickoffUtc", ""))

            for match in matches:
                try:
                    # 提取比赛信息
                    dtstart = datetime.fromisoformat(match["kickoffUtc"].replace("Z", "+00:00"))
                    is_finished = match.get("matchStatus") == "FINISHED"
                    stadium = match.get("matchStadium") or ""
                    home = match["homeTeamName"]
                    away = match["awayTeamName"]
                    # 获取具体的赛事名称（包含杯赛）
                    comp_name = match.get("leagueName", "未知赛事")
                    
                    # 构建 ICS Event
                    ev = Event()
                    ev.add("uid", match["id"] + "@goal-api")
                    ev.add("dtstart", dtstart)
                    ev.add("dtend", dtstart + timedelta(hours=2))
                    if stadium:
                        ev.add("location", stadium)

                    if is_finished:
                        s1 = match.get("homeTeamScore", "")
                        s2 = match.get("awayTeamScore", "")
                        # 标题格式：主队 比分 客队 [赛事名称]
                        match_title = f"{home} {s1}-{s2} {away} [{comp_name}]"
                        ev.add("summary", match_title)
                        ev.add("description", f"状态: 已完赛\n场地: {stadium}\n赛事: {comp_name}")
                        
                        # --- 暂时注释掉 TXT 记录 ---
                        # txt_lines.append(f"{dtstart.strftime('%Y-%m-%d %H:%M'):<20} | {home + ' ' + s1 + '-' + s2 + ' ' + away:<35} | {'已完赛':<6} | {comp_name:<20} | {stadium}")
                        # ---------------------------
                    else:
                        # 标题格式：主队 vs 客队 [赛事名称]
                        match_title = f"{home} vs {away} [{comp_name}]"
                        ev.add("summary", match_title)
                        ev.add("description", f"状态: 未开赛\n场地: {stadium}\n赛事: {comp_name}")
                        
                        # --- 暂时注释掉 TXT 记录 ---
                        # txt_lines.append(f"{dtstart.strftime('%Y-%m-%d %H:%M'):<20} | {home + ' vs ' + away:<35} | {'未开赛':<6} | {comp_name:<20} | {stadium}")
                        # ---------------------------
                        
                    cal.add_component(ev)
                except Exception as e:
                    print(f"    ⚠️ 解析比赛数据出错 {match.get('id')}: {e}")

            # 写入 ICS 文件
            (ICS_DIR / f"{file_id}.ics").write_bytes(cal.to_ical())
            
            # --- 暂时注释掉写入 TXT 文件 ---
            # (ICS_DIR / f"{file_id}.txt").write_text("\n".join(txt_lines), encoding="utf-8")
            # -----------------------------

            league_teams_json.append({
                "id": team_id, 
                "name": team_name, 
                "file": f"ics/{file_id}.ics"
                # --- 暂时注释掉 TXT 字段 ---
                # "txt": f"ics/{file_id}.txt"
                # ---------------------------
            })
            
            time.sleep(0.3) # 球队间的短暂休眠

        league_index.append({
            "id": league_id, 
            "name": league_name, 
            "teams": league_teams_json
        })
        print(f"✅ [{league_name}] 处理完成，共生成 {len(league_teams_json)} 支球队的数据文件。\n")

    # 4. 写入前端需要的 teams.json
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
    print(f"🎉 全部完成：共 {len(league_index)} 个联赛，{total_teams} 支球队的数据已生成。")


if __name__ == "__main__":
    main()
