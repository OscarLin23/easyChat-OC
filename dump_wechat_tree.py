import argparse
import os
from datetime import datetime


auto = None
ControlLocateError = RuntimeError
_center_of = None
_iter_controls = None
_point_in_zone = None
_safe_class_name = None
_safe_name = None
_safe_rect = None
_safe_type_name = None
find_wechat_window = None


NAME_KEYWORDS = [
    "消息",
    "聊天记录",
    "聊天記錄",
    "Chat History",
    "Message",
    "History",
]

EXCLUDED_NAME_KEYWORDS = [
    "视频号",
    "Channels",
    "影音號",
    "通讯录",
    "通訊錄",
    "Contacts",
    "设置",
    "Settings",
    "收藏",
    "Favorites",
    "导航",
]

EXCLUDED_CLASS_KEYWORDS = [
    "MainTabBar",
    "TitleBar",
    "XTabBarItem",
]


# 延迟加载运行时依赖，确保 --help 在缺少依赖时也能正常使用

def ensure_runtime():
    global auto
    global ControlLocateError
    global _center_of
    global _iter_controls
    global _point_in_zone
    global _safe_class_name
    global _safe_name
    global _safe_rect
    global _safe_type_name
    global find_wechat_window

    if auto is not None:
        return

    try:
        import uiautomation as imported_auto
    except ModuleNotFoundError:
        print("缺少依赖: uiautomation")
        print("请先安装项目依赖，例如执行: pip install -r requirements.txt")
        raise SystemExit(1)

    try:
        from locator import (
            ControlLocateError as ImportedControlLocateError,
            _center_of as imported_center_of,
            _iter_controls as imported_iter_controls,
            _point_in_zone as imported_point_in_zone,
            _safe_class_name as imported_safe_class_name,
            _safe_name as imported_safe_name,
            _safe_rect as imported_safe_rect,
            _safe_type_name as imported_safe_type_name,
            find_wechat_window as imported_find_wechat_window,
        )
    except ModuleNotFoundError as e:
        print(f"导入运行时模块失败: {e}")
        raise SystemExit(1)

    auto = imported_auto
    ControlLocateError = ImportedControlLocateError
    _center_of = imported_center_of
    _iter_controls = imported_iter_controls
    _point_in_zone = imported_point_in_zone
    _safe_class_name = imported_safe_class_name
    _safe_name = imported_safe_name
    _safe_rect = imported_safe_rect
    _safe_type_name = imported_safe_type_name
    find_wechat_window = imported_find_wechat_window

    auto.SetGlobalSearchTimeout(1.0)


# 安全获取子控件数量

def safe_children_count(control):
    try:
        return len(list(control.GetChildren()))
    except Exception:
        return -1


# 计算控件在窗口中的相对位置

def get_relative_rect(rect, window_rect):
    if not rect or not window_rect:
        return None

    left, top, right, bottom = rect
    win_left, win_top, win_right, win_bottom = window_rect
    win_width = max(1, win_right - win_left)
    win_height = max(1, win_bottom - win_top)

    return {
        "left": (left - win_left) / win_width,
        "top": (top - win_top) / win_height,
        "right": (right - win_left) / win_width,
        "bottom": (bottom - win_top) / win_height,
        "width": max(0, right - left) / win_width,
        "height": max(0, bottom - top) / win_height,
    }


# 是否位于右侧聊天相关区域

def in_chat_area(rect, window_rect):
    if not rect or not window_rect:
        return False

    relative = get_relative_rect(rect, window_rect)
    if not relative:
        return False

    point = _center_of(rect)
    in_right_zone = (
        _point_in_zone(point, window_rect, "right_middle")
        or _point_in_zone(point, window_rect, "right_bottom")
    )

    if not in_right_zone:
        return False

    # 排除横跨全窗口的大容器，否则 chat-only 会把整棵树都保留下来
    if relative["left"] < 0.18 and relative["width"] > 0.75:
        return False

    return True


# 文本截断，避免输出文件一行太长

def shorten(text, limit=80, show_all=False):
    text = (text or "").replace("\r", "\\r").replace("\n", "\\n")
    if show_all or len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


# 矩形格式化

def format_rect(rect):
    if not rect:
        return "None"
    return f"({rect[0]}, {rect[1]}, {rect[2]}, {rect[3]})"


# 采集控件树，并记录父子关系，方便后续过滤祖先/后代

def collect_records(root, max_depth):
    records = []
    ancestor_stack = []

    for index, (control, depth) in enumerate(_iter_controls(root, max_depth=max_depth)):
        while len(ancestor_stack) > depth:
            ancestor_stack.pop()

        parent_index = ancestor_stack[-1] if ancestor_stack else None
        rect = _safe_rect(control)
        record = {
            "index": index,
            "depth": depth,
            "parent_index": parent_index,
            "control": control,
            "name": _safe_name(control),
            "class_name": _safe_class_name(control),
            "type_name": _safe_type_name(control),
            "rect": rect,
            "children_count": safe_children_count(control),
        }
        records.append(record)
        ancestor_stack.append(index)

    return records


# 只保留右侧聊天相关区域，并把命中的祖先/后代一起保留，方便看树结构

def filter_chat_only(records, window_rect):
    matched = set()
    for record in records:
        if in_chat_area(record["rect"], window_rect):
            matched.add(record["index"])

    if not matched:
        return records

    keep = {0}
    for record in records:
        index = record["index"]
        parent_index = record["parent_index"]

        current = index
        while current is not None:
            if current in matched:
                keep.add(index)
                break
            current = records[current]["parent_index"]

        if index in matched:
            current = parent_index
            while current is not None:
                keep.add(current)
                current = records[current]["parent_index"]

    return [record for record in records if record["index"] in keep]


# 候选控件打分，帮助判断消息列表 / 输入区 / 系统提示等结构

def score_candidate(record, window_rect):
    score = 0
    reasons = []

    name = record["name"]
    class_name = record["class_name"]
    type_name = record["type_name"]
    rect = record["rect"]
    children_count = record["children_count"]

    lowered_name = name.lower()
    lowered_class = class_name.lower()
    lowered_type = type_name.lower()
    relative = get_relative_rect(rect, window_rect) if rect and window_rect else None

    if rect and window_rect:
        point = _center_of(rect)
        if _point_in_zone(point, window_rect, "right_middle"):
            score += 35
            reasons.append("位于 right_middle")
        elif _point_in_zone(point, window_rect, "right_bottom"):
            score += 25
            reasons.append("位于 right_bottom")
        elif _point_in_zone(point, window_rect, "left_middle") or _point_in_zone(point, window_rect, "left_top"):
            score -= 20
            reasons.append("位于左侧区域")

    if relative:
        if relative["left"] >= 0.28:
            score += 10
            reasons.append("左边界落在右侧内容区")
        if relative["width"] >= 0.45:
            score += 6
            reasons.append("宽度较大，像主内容区域")
        if relative["left"] < 0.18 and relative["width"] > 0.75:
            score -= 35
            reasons.append("横跨整窗，像外层容器")

    if "listcontrol" in lowered_type:
        score += 26
        reasons.append("类型像 ListControl")
    elif "panecontrol" in lowered_type:
        score += 16
        reasons.append("类型像 PaneControl")
    elif "groupcontrol" in lowered_type:
        score += 14
        reasons.append("类型像 GroupControl")
    elif "documentcontrol" in lowered_type:
        score += 18
        reasons.append("类型像 DocumentControl")
    elif "textcontrol" in lowered_type:
        score += 10
        reasons.append("类型像 TextControl")
    elif "editcontrol" in lowered_type:
        score += 20
        reasons.append("类型像 EditControl")

    if "toolbar" in lowered_type or "toolbar" in lowered_class:
        score += 12
        reasons.append("像工具栏")

    if "list" in lowered_class or "table" in lowered_class:
        score += 10
        reasons.append("类名像列表/表格")

    if "textedit" in lowered_class or "validatortextedit" in lowered_class:
        score += 16
        reasons.append("类名像输入框")

    if children_count >= 15:
        score += 16
        reasons.append(f"子节点较多({children_count})")
    elif children_count >= 5:
        score += 8
        reasons.append(f"有一定子节点({children_count})")
    elif children_count == 0:
        score -= 6
        reasons.append("无子节点")

    for keyword in NAME_KEYWORDS:
        if keyword.lower() in lowered_name:
            score += 28
            reasons.append(f"名称包含 {keyword}")
            break

    if any(keyword in lowered_class for keyword in ["message", "history", "chat"]):
        score += 10
        reasons.append("类名带聊天相关关键词")

    if rect:
        width = max(1, rect[2] - rect[0])
        height = max(1, rect[3] - rect[1])
        if width >= height * 2 and in_chat_area(rect, window_rect):
            score += 8
            reasons.append("形状偏横向，像消息列表/输入区")
        if height >= width * 2 and any(keyword in class_name for keyword in ["MainTabBar", "TitleBar"]):
            score -= 30
            reasons.append("形状偏纵向且像导航栏")

    for keyword in EXCLUDED_NAME_KEYWORDS:
        if keyword.lower() in lowered_name:
            score -= 45
            reasons.append(f"名称命中排除词 {keyword}")
            break

    for keyword in EXCLUDED_CLASS_KEYWORDS:
        if keyword.lower() in lowered_class:
            score -= 40
            reasons.append(f"类名命中排除词 {keyword}")
            break

    category = "聊天区候选"
    if "chatmessagepage" in lowered_class:
        category = "消息页面候选"
        score += 20
        reasons.append("类名直接命中 ChatMessagePage")
    elif "chatdetailview" in lowered_class:
        category = "聊天详情页候选"
        score += 18
        reasons.append("类名直接命中 ChatDetailView")
    elif "editcontrol" in lowered_type or "textedit" in lowered_class or "validatortextedit" in lowered_class:
        category = "输入框候选"
    elif "toolbar" in lowered_type or "toolbar" in lowered_class:
        category = "输入工具栏候选"
    elif "listcontrol" in lowered_type or "list" in lowered_class or "table" in lowered_class:
        category = "消息列表候选"
    elif "textcontrol" in lowered_type:
        category = "文本/时间/系统提示候选"

    return score, category, reasons


# 主输出里的一行格式

def format_record_line(record, show_all_names=False):
    indent = "  " * record["depth"]
    return (
        f"{indent}- idx={record['index']:04d} "
        f"depth={record['depth']} "
        f"type={record['type_name']} "
        f"name='{shorten(record['name'], show_all=show_all_names)}' "
        f"class='{shorten(record['class_name'], show_all=show_all_names)}' "
        f"rect={format_rect(record['rect'])} "
        f"children={record['children_count']}"
    )


# 候选输出格式

def format_candidate_block(record, score, category, reasons, show_all_names=False):
    lines = [
        f"score={score:>3} category={category}",
        f"  idx={record['index']} depth={record['depth']}",
        f"  type={record['type_name']}",
        f"  name='{shorten(record['name'], limit=200, show_all=show_all_names)}'",
        f"  class='{shorten(record['class_name'], limit=200, show_all=show_all_names)}'",
        f"  rect={format_rect(record['rect'])}",
        f"  children={record['children_count']}",
        f"  reasons={'; '.join(reasons) if reasons else '无'}",
    ]
    return "\n".join(lines)


# 生成输出文件路径

def resolve_output_paths(args):
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    mode = "full" if args.full else "chat_only"

    output_path = args.output or os.path.join(
        os.getcwd(),
        f"wechat_tree_{mode}_{timestamp}.txt",
    )

    candidates_output_path = None
    if args.candidates:
        candidates_output_path = args.candidates_output or os.path.join(
            os.getcwd(),
            f"wechat_tree_candidates_{mode}_{timestamp}.txt",
        )

    return output_path, candidates_output_path


# 构建命令行参数

def build_parser():
    parser = argparse.ArgumentParser(description="导出当前微信窗口控件树，并分析疑似聊天区候选控件。")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument("--full", action="store_true", help="导出整个微信窗口控件树")
    mode_group.add_argument("--chat-only", action="store_true", help="仅导出右侧聊天相关区域（默认推荐模式）")

    parser.add_argument("--depth", type=int, default=12, help="遍历控件树的最大深度，默认 12")
    parser.add_argument("--output", default="", help="主输出文件路径")
    parser.add_argument("--candidates", action="store_true", help="额外输出候选控件分析文件")
    parser.add_argument("--candidates-output", default="", help="候选输出文件路径")
    parser.add_argument("--show-all-names", action="store_true", help="输出完整名称，不做截断")
    return parser


# 写主控件树输出

def write_tree_output(output_path, records, all_records, root_record, mode, depth, show_all_names):
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("# 微信控件树导出\n\n")
        f.write(f"抓取时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"导出模式: {mode}\n")
        f.write(f"最大深度: {depth}\n")
        f.write(f"微信窗口名称: {root_record['name']}\n")
        f.write(f"微信窗口类型: {root_record['type_name']}\n")
        f.write(f"微信窗口类名: {root_record['class_name']}\n")
        f.write(f"微信窗口矩形: {format_rect(root_record['rect'])}\n")
        f.write(f"总控件数: {len(all_records)}\n")
        f.write(f"本次输出控件数: {len(records)}\n\n")
        f.write("## 控件树\n\n")
        for record in records:
            f.write(format_record_line(record, show_all_names=show_all_names) + "\n")


# 写候选分析输出

def write_candidates_output(output_path, records, window_rect, show_all_names):
    scored = []
    for record in records:
        score, category, reasons = score_candidate(record, window_rect)
        if score > 0:
            scored.append((score, category, reasons, record))

    scored.sort(key=lambda item: item[0], reverse=True)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write("# 微信聊天区候选控件分析\n\n")
        f.write(f"抓取时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"候选数量: {len(scored)}\n\n")
        for score, category, reasons, record in scored[:60]:
            f.write(format_candidate_block(record, score, category, reasons, show_all_names=show_all_names))
            f.write("\n\n")

    return scored


# 主入口

def main():
    parser = build_parser()
    args = parser.parse_args()
    ensure_runtime()

    mode = "full" if args.full else "chat_only"
    output_path, candidates_output_path = resolve_output_paths(args)

    try:
        root = find_wechat_window()
        all_records = collect_records(root, args.depth)
        if not all_records:
            raise RuntimeError("未读取到任何控件")

        root_record = all_records[0]
        window_rect = root_record["rect"]

        if args.full:
            records = all_records
        else:
            records = filter_chat_only(all_records, window_rect)

        write_tree_output(
            output_path=output_path,
            records=records,
            all_records=all_records,
            root_record=root_record,
            mode=mode,
            depth=args.depth,
            show_all_names=args.show_all_names,
        )

        print(f"控件树已导出: {output_path}")
        print(f"导出模式: {mode}")
        print(f"总控件数: {len(all_records)}，本次输出控件数: {len(records)}")

        if args.candidates:
            scored = write_candidates_output(
                output_path=candidates_output_path,
                records=records,
                window_rect=window_rect,
                show_all_names=args.show_all_names,
            )
            print(f"候选分析已导出: {candidates_output_path}")
            print(f"候选数量: {len(scored)}")

    except ControlLocateError as e:
        print(f"定位微信窗口失败: {e}")
        raise SystemExit(1)
    except Exception as e:
        print(f"导出失败: {e}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
