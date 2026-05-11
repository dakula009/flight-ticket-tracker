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


def format_telegram(data: dict) -> str:
    """将 search.py 结果格式化为 Telegram 消息。"""
    best = data.get("overall_best")
    if not best:
        return "⚠️ 本次搜索未找到有效航班结果"

    price = best["best_price"]
    dep = best["dep"]
    ret = best["ret"]
    airline = best.get("airline", "?")
    alert = data.get("alert", False)
    prev_low = data.get("prev_all_time_low")

    lines = []

    # === 第一行：价格变动 ===
    if alert:
        lines.append(f"🚨 *新低！历史最低 ${price}！*")
        lines.append("")
        lines.append(f"从之前的 ${prev_low} 降至 ${price}，直降 ${prev_low - price}！")
        lines.append("")
    else:
        lines.append(f"价格没变：当前最佳仍是 ${price}（历史最低 ${prev_low or price}）")
        lines.append("")

    # === 最佳结果 ===
    lines.append(f"🏆 *{dep} → {ret} · ${price} · {airline} · ≤1停*")
    lines.append("")

    # 预订链接
    urls = best.get("booking_urls", [])
    for u in urls:
        lines.append(f"🔗 {u}")
    if not urls:
        lines.append("(无预订链接)")

    lines.append("")
    lines.append("━" * 20)
    lines.append("")

    # === 排名前5 ===
    ranked = data.get("ranked_pairs", [])
    if ranked:
        lines.append("*📊 最便宜组合 Top 5：*")
        for i, r in enumerate(ranked[:5], 1):
            shape_label = {
                "round_trip": "往返",
            }.get(r.get("best_shape", ""), r.get("best_shape", "单程"))
            lines.append(
                f"  {i}. {r['dep']}→{r['ret']} · ${r['best_price']} · "
                f"{r.get('airline','?')} · {shape_label}"
            )

    lines.append("")
    lines.append("━" * 20)
    lines.append("")

    # === 查询概况 ===
    lines.append(
        f"🕒 {data.get('timestamp', '?')}\n"
        f"扫描 {data.get('total_queries', '?')} 条航线，成功 {data.get('successful_queries', '?')} 条"
    )

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description="全量搜索 SFO→CKG 航班并输出 Telegram 格式消息"
    )
    parser.add_argument("--limit-pairs", type=int, default=None, help="仅测试前 N 组日期")
    args = parser.parse_args()

    _, data = run_search(args.limit_pairs)
    msg = format_telegram(data)
    print(msg)


if __name__ == "__main__":
    main()
