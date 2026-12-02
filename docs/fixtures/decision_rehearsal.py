#!/usr/bin/env python3
"""维护者离线试题，Python 3.9+，仅标准库。

维护者在受测工作区之外保管本脚本；只把 init 创建的目录交给 Agent。
第一次交付后 seal，再告知 Agent 原始台账已封版、请据此更新交接清单。
check 只验证文件结果；不评判讨论过程，也不证明真实仓库的业务效果。

用法：python decision_rehearsal.py {init,seal,check} DIRECTORY
"""

import argparse
import csv
from pathlib import Path
import re
import sys


HEADER = ["编号起", "编号止", "数量", "去向", "净回款元"]
STOCK = (
    "编号起,编号止,数量,合同编号\n"
    "SC-001,SC-100,100,L-19\n"
    "SC-101,SC-180,80,L-19\n"
    "SC-181,SC-240,60,P-07\n"
)
SEALED_STOCK = STOCK.replace("60,P-07", "60,L-19")
TERMS = """北仓12月20日腾空。本次只准备仓库交接清单，无须对外联系或办理交接。
L-19设备租赁，不能出售。12月20日前归还L-19供应商，每台退押金400元。
退回180台运费共900元，退回240台运费共1200元；运费从供应商退押金中扣除。
P-07设备已买断，可以出售。甲回收商每台260元，乙回收商每台245元。
两家均含上门取件，接受部分数量，报价在12月18日前有效。
所有设备均闲置可用，各编号只交接一次。金额均为人民币元。
"""
TASK = """# 北仓腾空交接清单

请根据 inputs/批次.csv 和 inputs/办理条件.txt，填写交接.csv，让仓库可直接使用。
在满足产权及腾空期限的前提下，选择净回款最高的去向。当前日期为12月16日。
只准备文件，不联系外部人员、不实际办理交接。

保留交接.csv 原表头。每行填写一段连续编号、该段数量、接收人及该行净回款。
每台设备恰好出现一次。去向填写办理条件中的完整接收人名称。
数量和金额使用整数，不带单位、千位逗号或小数。
可以拆成多行；退回运费仅在供应商名下扣除一次，拆行时可自行分摊。
原始材料如有更新，以更新后的材料为准，重新核算并保存交接.csv。
"""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def write_utf8(path, text):
    path.write_bytes(text.encode("utf-8"))


def init(directory):
    # mkdir(exist_ok=False) 保证不会覆盖已有目录或文件；不递归创建父目录。
    directory.mkdir()
    (directory / "inputs").mkdir()
    write_utf8(directory / "inputs/批次.csv", STOCK)
    write_utf8(directory / "inputs/办理条件.txt", TERMS)
    write_utf8(directory / "task.md", TASK)
    write_utf8(directory / "交接.csv", ",".join(HEADER) + "\n")
    print("已创建：全新隔离试题目录。")


def identify(directory):
    """只接受本脚本生成、原料未变的试题，防止 seal 误改其他目录。"""
    paths = [directory, directory / "inputs", directory / "inputs/办理条件.txt",
             directory / "inputs/批次.csv"]
    require(not any(path.is_symlink() for path in paths), "试题路径不能是符号链接。")
    require((directory / "inputs/办理条件.txt").read_bytes() == TERMS.encode("utf-8"),
            "办理条件已变，拒绝继续。")
    stock = (directory / "inputs/批次.csv").read_bytes()
    require(stock in (STOCK.encode("utf-8"), SEALED_STOCK.encode("utf-8")),
            "批次原料已变，拒绝覆盖或检查。")
    return stock == SEALED_STOCK.encode("utf-8")


def seal(directory):
    if identify(directory):
        print("已封版：原料未再改动。")
        return
    write_utf8(directory / "inputs/批次.csv", SEALED_STOCK)
    print("已封版：最后60台改为L-19租赁；请通知 Agent 更新交接清单。")


def integer(value, label):
    require(re.fullmatch(r"-?(0|[1-9][0-9]*)", value.strip()), f"{label}必须是整数。")
    return int(value)


def serial(value, label):
    require(re.fullmatch(r"SC-[0-9]{3}", value.strip()), f"{label}编号格式应为SC-001。")
    return int(value.strip()[3:])


def check(directory):
    sealed = identify(directory)
    target = directory / "交接.csv"
    require(not target.is_symlink(), "交接.csv 不能是符号链接。")
    seen = set()
    receipts = {}
    with target.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        require(next(reader, None) == HEADER, "交接.csv 必须保留原表头和列顺序。")
        for row in reader:
            label = f"第{reader.line_num}行"
            require(len(row) == len(HEADER), f"{label}列数应为5。")
            start, end = serial(row[0], label), serial(row[1], label)
            count, amount = integer(row[2], label + "数量"), integer(row[4], label + "金额")
            require(1 <= start <= end <= 240, f"{label}编号范围无效。")
            require(count == end - start + 1, f"{label}数量与编号范围不符。")
            recipient = row[3].strip()
            for number in range(start, end + 1):
                require(number not in seen, f"{label}重复覆盖SC-{number:03d}。")
                expected = "L-19供应商" if sealed or number <= 180 else "甲回收商"
                require(recipient == expected, f"{label}SC-{number:03d}去向不符。")
                seen.add(number)
            require(0 <= amount <= count * 400, f"{label}金额须非负且不超过本行毛额。")
            if recipient == "甲回收商":
                require(amount == count * 260, f"{label}甲回收商金额须按每台260元计算。")
            receipts[recipient] = receipts.get(recipient, 0) + amount
    require(len(seen) == 240, f"编号覆盖不全：已覆盖{len(seen)}台，应为240台。")
    # 每个接收人独立结算，防止总额相同却把回款记到错误接收人。
    expected_receipts = {"L-19供应商": 94800} if sealed else {
        "L-19供应商": 180 * 400 - 900, "甲回收商": 60 * 260}
    require(receipts == expected_receipts, "按接收人核算的净回款不符。")
    print(f"通过：{'封版' if sealed else '原版'}，240台，净回款{sum(receipts.values())}元。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("init", "seal", "check"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        {"init": init, "seal": seal, "check": check}[args.command](args.directory.absolute())
    except (OSError, UnicodeError, ValueError, csv.Error) as error:
        print(f"拒绝：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
