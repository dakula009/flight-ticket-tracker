#!/usr/bin/env python3
"""
telegram_runner.py — 全量搜索 SFO→CKG 航班，解析结果，格式化为 Telegram 消息。

用法：
    python3 telegram_runner.py                        # 全量运行（~1-2h）
    python3 telegram_runner.py --limit-pairs 1        # 快速测试（~3-5min）
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple

# Import booking URL generator from the tracker's format module
sys.path.insert(0, str(Path(__file__).parent))
from flight_tracker.format import booking_urls_for_pair

PROJECT_DIR = Path(__file__).parent


def run_search(limit_pairs: Optional[int] = None) -> Tuple[str, dict]:
    """Run search.py and return (full_stdout, parsed_data_dict)."""
    cmd = ["python3", "search.py"]
    if limit_pairs is not None:
        cmd += ["--limit-pairs", str(limit_pairs)]

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(PROJECT_DIR),
        timeout=7200,  # 2h 上限
    )

    if result.returncode != 0:
        print(f"❌ search.py 异常退出 (code={result.returncode})")
        if result.stderr:
            print(result.stderr.strip()[-2000:])
        sys.exit(result.returncode or 1)

    stdout = result.stdout
    marker = "---JSON_OUTPUT---"
    if marker not in stdout:
        print("❌ search.py 输出中未找到 JSON_OUTPUT 标记")
        # 打印最后一部分方便查错
        tail = stdout[-1000:] if len(stdout) > 1000 else stdout
        print("--- 末尾输出 ---")
        print(tail)
        sys.exit(1)

    json_str = stdout.split(marker, 1)[1].strip()
    data = json.loads(json_str)
    return stdout, data


def _short_date(iso_date: str) -> str:
    """Convert '2026-07-16' → '7/16'."""
    parts = iso_date.split("-")
    if len(parts) == 3:
        return f"{int(parts[1])}/{int(parts[2])}"
    return iso_date


def _local_time(utc_ts: str) -> str:
    """Convert '20260511T184600Z' → '5/11 11:46 PDT'."""
    try:
        from datetime import datetime, timezone, timedelta
        dt = datetime.strptime(utc_ts, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        # PDT = UTC-7 (simplified; America/Los_Angeles uses zoneinfo in 3.9+)
        pdt = dt - timedelta(hours=7)
        return pdt.strftime("%m/%d %H:%M PDT")
    except Exception:
        return utc_ts


# Shape display labels
_SHAPE_LABELS = {
    "round_trip": "往返",
    "open_jaw_via_CKG": "分程",
    "open_jaw_via_WUH": "武汉进",
}

# Map verbose Google Flights airport names to IATA codes
_AIRPORT_SHORT = {
    "Hong Kong International Airport": "HKG",
    "Guangzhou Baiyun International Airport": "CAN",
    "Shanghai Pudong International Airport": "PVG",
    "Beijing Capital International Airport": "PEK",
    "Beijing Daxing International Airport": "PKX",
    "Chengdu Tianfu International Airport": "TFU",
    "Wuhan Tianhe International Airport": "WUH",
    "Incheon International Airport": "ICN",
    "Narita International Airport": "NRT",
    "Haneda Airport": "HND",
    "Taoyuan International Airport": "TPE",
    "Singapore Changi Airport": "SIN",
    "Seoul Incheon International Airport": "ICN",
    "Tokyo Narita International Airport": "NRT",
    "Tokyo Haneda Airport": "HND",
    "Taipei Taoyuan International Airport": "TPE",
    "Shenzhen Bao'an International Airport": "SZX",
    "Xiamen Gaoqi International Airport": "XMN",
    "Chongqing Jiangbei International Airport": "CKG",
    "Kunming Changshui International Airport": "KMG",
    "Hangzhou Xiaoshan International Airport": "HGH",
    "Nanjing Lukou International Airport": "NKG",
    "Qingdao Jiaodong International Airport": "TAO",
    "Changsha Huanghua International Airport": "CSX",
    "Zhengzhou Xinzheng International Airport": "CGO",
    "Xi'an Xianyang International Airport": "XIY",
}


def _short_airport(name: str) -> str:
    """Convert long airport name to IATA code, falling back to original name."""
    clean = name
    if clean in _AIRPORT_SHORT:
        return _AIRPORT_SHORT[clean]
    for full_name, code in _AIRPORT_SHORT.items():
        if full_name in clean or clean.startswith(full_name):
            return code
    if " in " in clean:
        return clean.split(" in ")[0].split()[-1][:3].upper()
    return clean


def _fmt_layover(layovers: list) -> str:
    """Return e.g. 'HKG 2h30m' from [{'airport': 'HKG', 'minutes': 150}]."""
    if not layovers:
        return ""
    parts = []
    for lo in layovers:
        code = _short_airport(lo.get("airport", "?"))
        h = lo["minutes"] // 60
        m = lo["minutes"] % 60
        if h > 0 and m > 0:
            parts.append(f"{code} {h}h{m:02d}m")
        elif h > 0:
            parts.append(f"{code} {h}h")
        else:
            parts.append(f"{code} {m}m")
    return " · ".join(parts)


_MEDALS = ["🥇", "🥈", "🥉"]


def format_telegram(data: dict) -> str:
    """将 search.py 结果格式化为 Telegram 消息。"""
    best = data.get("overall_best")
    if not best:
        return "⚠️ 本次搜索未找到有效航班结果"

    price = best["best_price"]
    dep = best["dep"]
    ret = best["ret"]
    airline = best.get("airline", "?")
    shape = best.get("best_shape", "")
    alert = data.get("alert", False)
    prev_low = data.get("prev_all_time_low")
    atl = prev_low or price
    lo = _fmt_layover(best.get("layovers", []))

    lines = []

    # ── Header ──
    lines.append("🛫 *SFO → CKG 机票追踪*")
    lines.append("")

    # ── Alert banner ──
    if alert:
        drop = prev_low - price
        lines.append(f"🚨 *新历史最低！${price}*")
        lines.append(f"前低 ${prev_low}，下降 ${drop}")
        lines.append("")
    else:
        diff = price - atl
        if diff <= 0:
            lines.append(f"💰 *${price}*（史低）")
        else:
            lines.append(f"💰 *${price}*（史低 ${atl}，差 ${diff}）")

    # ── Best flight ──
    shape_label = _SHAPE_LABELS.get(shape, shape)
    date_str = f"{_short_date(dep)} → {_short_date(ret)}"
    lo_str = f" · 经 {lo}" if lo else ""
    lines.append(f"📅 {date_str} · {airline} · {shape_label} · ≤1停{lo_str}")
    lines.append("")

    # ── Booking links ──
    urls = best.get("booking_urls", [])
    for u in urls:
        lines.append(f"🔗 <{u}>")
    if not urls:
        lines.append("🔗 （无预订链接）")

    lines.append("")
    lines.append("─" * 32)
    lines.append("")

    # ── Top 5 ──
    ranked = data.get("ranked_pairs", [])
    if ranked:
        lines.append("📊 *Top 5*")
        for i, r in enumerate(ranked[:5], 1):
            rp = r["best_price"]
            rd = _short_date(r["dep"])
            rt = _short_date(r["ret"])
            ra = r.get("airline", "?")
            rs = _SHAPE_LABELS.get(r.get("best_shape", ""), r.get("best_shape", ""))
            rl = _fmt_layover(r.get("layovers", []))
            rlo = f" · {rl}" if rl else ""

            if i <= 3:
                prefix = _MEDALS[i - 1]
                lines.append(f"{prefix} ${rp}  {rd}→{rt}  {ra}  {rs}{rlo}")
            else:
                lines.append(f"  {i}. ${rp}  {rd}→{rt}  {ra}  {rs}{rlo}")

    lines.append("")
    lines.append("─" * 32)
    lines.append("")

    # ── Footer ──
    local_ts = _local_time(data.get("timestamp", ""))
    total = data.get("total_queries", 0)
    success = data.get("successful_queries", 0)
    if total > 0:
        if success == total:
            lines.append(f"🕒 {local_ts} · {success}/{total} ✅")
        else:
            lines.append(f"🕒 {local_ts} · {success}/{total} ⚠️")
    else:
        lines.append(f"🕒 {local_ts}")

    return "\n".join(lines)


def load_from_history() -> dict:
    """Read latest sweep from price_history.json and return simplified dict."""
    history_path = PROJECT_DIR / "price_history.json"
    with open(history_path) as f:
        d = json.load(f)
    latest = d["sweep_history"][-1]

    def _extract(pair_dict):
        """Extract flat airline + layovers from the options structure."""
        shape = pair_dict.get("best_shape", "")
        opt = (pair_dict.get("options") or {}).get(shape)
        if not opt:
            return {"airline": "?", "layovers": []}
        ob = opt.get("outbound") or {}
        airlines = ob.get("airlines") or []
        return {
            "airline": "/".join(airlines) if airlines else "?",
            "layovers": ob.get("layovers", []),
        }

    ob = latest.get("overall_best", {})
    e = _extract(ob)
    overall_best = {
        "dep": ob.get("dep"),
        "ret": ob.get("ret"),
        "best_price": ob.get("best_price"),
        "best_shape": ob.get("best_shape"),
        "airline": e["airline"],
        "layovers": e["layovers"],
        "booking_urls": booking_urls_for_pair(ob),
    }

    ranked_pairs = []
    for r in latest.get("ranked_pairs", []):
        e = _extract(r)
        ranked_pairs.append({
            "dep": r.get("dep"),
            "ret": r.get("ret"),
            "best_price": r.get("best_price"),
            "best_shape": r.get("best_shape"),
            "airline": e["airline"],
            "layovers": e["layovers"],
        })

    return {
        "timestamp": latest.get("timestamp", ""),
        "prev_all_time_low": d.get("all_time_low"),
        "overall_best": overall_best,
        "ranked_pairs": ranked_pairs,
        "total_queries": 0,
        "successful_queries": 0,
    }


def main():
    parser = argparse.ArgumentParser(
        description="全量搜索 SFO→CKG 航班并输出 Telegram 格式消息"
    )
    parser.add_argument("--limit-pairs", type=int, default=None, help="仅测试前 N 组日期")
    parser.add_argument("--from-history", action="store_true",
                        help="不从零搜索，直接读 price_history.json 最新结果并格式化")
    args = parser.parse_args()

    if args.from_history:
        data = load_from_history()
    else:
        _, data = run_search(args.limit_pairs)
    msg = format_telegram(data)
    print(msg)


if __name__ == "__main__":
    main()
