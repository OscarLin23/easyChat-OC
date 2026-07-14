import json
import os

import uiautomation as auto

from selectors import ROLE_SELECTORS, SEARCH_BOX, SEND_BUTTON, SEARCH_RESULTS, INPUT_TOOLBAR, CHAT_TAB, SESSION_LIST


class ControlLocateError(RuntimeError):
    pass


_CACHE_PATH = os.path.join(os.path.dirname(__file__), "wechat_runtime_cache.json")
_LOG_PATH = os.path.join(os.path.dirname(__file__), "wechat_locator_debug.log")


def _log(message: str):
    line = f"[locator] {message}"
    print(line)
    try:
        with open(_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _safe_name(control):
    try:
        return control.Name or ""
    except Exception:
        return ""


def _safe_class_name(control):
    try:
        return control.ClassName or ""
    except Exception:
        return ""


def _safe_type_name(control):
    try:
        return control.ControlTypeName or type(control).__name__
    except Exception:
        return type(control).__name__


def _safe_rect(control):
    try:
        rect = control.BoundingRectangle
        return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        return None


def _center_of(rect):
    left, top, right, bottom = rect
    return (left + right) / 2, (top + bottom) / 2


def _point_in_zone(point, window_rect, zone):
    if not window_rect:
        return False
    left, top, right, bottom = window_rect
    x, y = point
    width = max(1, right - left)
    height = max(1, bottom - top)
    rx = (x - left) / width
    ry = (y - top) / height

    if zone == "left_top":
        return rx <= 0.45 and ry <= 0.35
    if zone == "left_middle":
        return rx <= 0.45 and 0.15 <= ry <= 0.75
    if zone == "right_middle":
        return rx >= 0.45 and 0.20 <= ry <= 0.85
    if zone == "right_bottom":
        return rx >= 0.55 and ry >= 0.65
    return False


def _load_cache():
    if not os.path.exists(_CACHE_PATH):
        return {}
    try:
        with open(_CACHE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_cache(cache):
    try:
        with open(_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2, ensure_ascii=False)
    except Exception:
        pass


def _cache_key(version_label: str, locale: str, role: str):
    return f"{version_label}::{locale}::{role}"


def _matches_cache_hint(control, hint):
    if not hint:
        return False
    name = _safe_name(control)
    class_name = _safe_class_name(control)
    type_name = _safe_type_name(control)
    return (
        hint.get("name") == name and
        hint.get("class_name") == class_name and
        hint.get("type_name") == type_name
    )


def _name_matches(name: str, name_candidates=None):
    if not name_candidates:
        return True

    lowered_name = name.lower()
    for candidate in name_candidates:
        if not candidate:
            continue
        lowered_candidate = candidate.lower()
        if lowered_name == lowered_candidate or lowered_candidate in lowered_name:
            return True
    return False


def _cache_matches_request(control, name_candidates=None):
    return _name_matches(_safe_name(control), name_candidates)


def _describe(control):
    return (
        f"type={_safe_type_name(control)}, "
        f"name={_safe_name(control)!r}, "
        f"class={_safe_class_name(control)!r}, "
        f"rect={_safe_rect(control)}"
    )


def find_wechat_window():
    focused = auto.GetFocusedControl()

    control = focused
    outermost_mmui = None
    depth_guard = 0
    while control and depth_guard < 20:
        if _safe_class_name(control).startswith("mmui"):
            outermost_mmui = control
        try:
            control = control.GetParentControl()
        except Exception:
            break
        depth_guard += 1

    if outermost_mmui is not None:
        _log(f"微信窗口命中父链最外层控件: {_describe(outermost_mmui)}")
        return outermost_mmui

    desktop = auto.GetRootControl()
    for child in desktop.GetChildren():
        if _safe_class_name(child).startswith("mmui"):
            _log(f"微信窗口命中桌面子控件: {_describe(child)}")
            return child

    raise ControlLocateError("无法定位微信主窗口")


def _iter_controls(root, max_depth=10):
    stack = [(root, 0)]
    while stack:
        control, depth = stack.pop()
        yield control, depth
        if depth >= max_depth:
            continue
        try:
            children = list(control.GetChildren())
        except Exception:
            children = []
        for child in reversed(children):
            stack.append((child, depth + 1))


def _is_navigation_like_toolbar(control):
    name = _safe_name(control)
    class_name = _safe_class_name(control)
    rect = _safe_rect(control)

    if any(keyword in name for keyword in ["导航"]):
        return True

    if any(keyword in class_name for keyword in ["MainTabBar", "TitleBar"]):
        return True

    if rect:
        left, top, right, bottom = rect
        width = max(1, right - left)
        height = max(1, bottom - top)
        if height >= width * 2:
            return True

    return False


def _score_control(role, control, window_rect, name_candidates=None, class_excludes=None):
    score = 0
    type_name = _safe_type_name(control)
    name = _safe_name(control)
    class_name = _safe_class_name(control)
    rect = _safe_rect(control)

    selector = ROLE_SELECTORS[role]

    if role == SEARCH_BOX:
        if "EditControl" not in type_name and "TextEdit" not in class_name and "ValidatorTextEdit" not in class_name:
            return -100
    elif role == INPUT_TOOLBAR:
        if "ToolBar" not in type_name and "ToolBar" not in class_name:
            return -100
        if _is_navigation_like_toolbar(control):
            return -100
    elif role == CHAT_TAB:
        if "ButtonControl" not in type_name:
            return -100
        if any(excluded in name for excluded in ["视频号", "Channels", "影音號", "通讯录", "通訊錄", "收藏", "Favorites", "设置", "Settings"]):
            return -100

    if any(keyword in type_name for keyword in selector["type_keywords"]):
        score += 30

    if name_candidates:
        for candidate in name_candidates:
            if candidate and candidate.lower() == name.lower():
                score += 35
                break
            if candidate and candidate.lower() in name.lower():
                score += 20
                break

    if class_excludes and any(excluded in class_name for excluded in class_excludes):
        score -= 50

    if rect:
        point = _center_of(rect)
        if _point_in_zone(point, window_rect, selector["preferred_zone"]):
            score += 25

    if role in (SEARCH_RESULTS, SESSION_LIST):
        if "ListControl" in type_name:
            score += 20
        elif any(keyword in class_name for keyword in ["Table", "List"]):
            score += 10
        else:
            return -100

        try:
            children = control.GetChildren()
            if children:
                score += 10
        except Exception:
            pass

    if role == SESSION_LIST and rect:
        left, top, right, bottom = rect
        width = max(1, right - left)
        height = max(1, bottom - top)
        if 180 <= width <= 900:
            score += 15
        if height >= 220:
            score += 10

    if role == INPUT_TOOLBAR:
        if rect:
            left, top, right, bottom = rect
            width = max(1, right - left)
            height = max(1, bottom - top)
            if width >= height:
                score += 20
        if "ToolBar" in type_name:
            score += 20
        elif "ToolBar" in class_name:
            score += 10
        else:
            return -100

    if role in (SEND_BUTTON, SEARCH_BOX, CHAT_TAB) and name_candidates and not _name_matches(name, name_candidates):
        return -100

    return score


def _validate_search_box(control, name_candidates=None):
    type_name = _safe_type_name(control)
    class_name = _safe_class_name(control)
    name = _safe_name(control)
    if "EditControl" not in type_name and "TextEdit" not in class_name:
        return False
    if not _name_matches(name, name_candidates):
        return False

    try:
        control.Click()
        return True
    except Exception:
        return False


def _validate_send_button(control, name_candidates=None):
    type_name = _safe_type_name(control)
    name = _safe_name(control)
    return "ButtonControl" in type_name and bool(name) and _name_matches(name, name_candidates)


def _validate_search_results(control):
    type_name = _safe_type_name(control)
    class_name = _safe_class_name(control)
    if "EditControl" in type_name or "ValidatorTextEdit" in class_name:
        return False

    try:
        children = control.GetChildren()
    except Exception:
        return False

    if not children:
        return False

    for child in children:
        child_class = _safe_class_name(child)
        child_type = _safe_type_name(child)
        if "XTableCell" in child_class:
            continue
        if any(keyword in child_type for keyword in ["ListItemControl", "ButtonControl", "TextControl"]):
            return True
        if any(keyword in child_class for keyword in ["Table", "List", "Item"]):
            return True

    return False


def _validate_session_list(control):
    type_name = _safe_type_name(control)
    class_name = _safe_class_name(control)
    if "EditControl" in type_name or "ValidatorTextEdit" in class_name:
        return False

    try:
        children = list(control.GetChildren())
    except Exception:
        return False

    if not children:
        return False

    valid_rows = 0
    for child in children[:20]:
        child_class = _safe_class_name(child)
        child_type = _safe_type_name(child)
        child_rect = _safe_rect(child)

        if any(keyword in child_class for keyword in ["Scroll", "Header"]):
            continue

        if child_rect:
            left, top, right, bottom = child_rect
            width = max(1, right - left)
            height = max(1, bottom - top)
            if width < 120 or height < 28:
                continue

        if any(keyword in child_type for keyword in ["ListItemControl", "PaneControl", "GroupControl"]):
            valid_rows += 1
            continue

        if any(keyword in child_class for keyword in ["Table", "List", "Item", "Cell"]):
            valid_rows += 1

    return valid_rows > 0


def _validate_chat_tab(control, name_candidates=None):
    type_name = _safe_type_name(control)
    name = _safe_name(control)
    if "ButtonControl" not in type_name:
        return False
    if any(excluded in name for excluded in ["视频号", "Channels", "影音號", "通讯录", "通訊錄", "收藏", "Favorites", "设置", "Settings"]):
        return False
    return bool(name) and _name_matches(name, name_candidates)


def _validate_input_toolbar(control):
    type_name = _safe_type_name(control)
    class_name = _safe_class_name(control)
    if "ToolBar" not in type_name and "ToolBar" not in class_name:
        return False
    if _is_navigation_like_toolbar(control):
        return False

    try:
        control.Click()
        return True
    except Exception:
        return False


def _validate(role, control, name_candidates=None):
    if role == SEARCH_BOX:
        return _validate_search_box(control, name_candidates=name_candidates)
    if role == SEND_BUTTON:
        return _validate_send_button(control, name_candidates=name_candidates)
    if role == SEARCH_RESULTS:
        return _validate_search_results(control)
    if role == SESSION_LIST:
        return _validate_session_list(control)
    if role == INPUT_TOOLBAR:
        return _validate_input_toolbar(control)
    if role == CHAT_TAB:
        return _validate_chat_tab(control, name_candidates=name_candidates)
    return True


def _remember(version_label, locale, role, control):
    cache = _load_cache()
    cache[_cache_key(version_label, locale, role)] = {
        "name": _safe_name(control),
        "class_name": _safe_class_name(control),
        "type_name": _safe_type_name(control),
    }
    _save_cache(cache)
    _log(f"缓存控件 {role}: {_describe(control)}")


def find_control(role: str, version_label: str, locale: str, name_candidates=None, class_excludes=None, max_depth=10):
    _log(f"开始定位控件 role={role}, version={version_label}, locale={locale}")
    window = find_wechat_window()
    window_rect = _safe_rect(window)
    cache = _load_cache()
    hint = cache.get(_cache_key(version_label, locale, role))

    controls = list(_iter_controls(window, max_depth=max_depth))
    _log(f"枚举控件数量 role={role}: {len(controls)}")

    if hint:
        _log(f"命中缓存提示 role={role}: {hint}")
        for control, _depth in controls:
            if (
                _matches_cache_hint(control, hint)
                and _cache_matches_request(control, name_candidates)
                and _validate(role, control, name_candidates=name_candidates)
            ):
                _log(f"缓存命中成功 role={role}: {_describe(control)}")
                return control
        _log(f"缓存命中失败，继续扫描 role={role}")

    scored = []
    for control, _depth in controls:
        score = _score_control(role, control, window_rect, name_candidates=name_candidates, class_excludes=class_excludes)
        if score > 0:
            scored.append((score, control))

    scored.sort(key=lambda item: item[0], reverse=True)
    for score, control in scored[:5]:
        _log(f"候选控件 role={role}, score={score}: {_describe(control)}")

    for score, control in scored[:15]:
        if _validate(role, control, name_candidates=name_candidates):
            _log(f"动态定位成功 role={role}, score={score}: {_describe(control)}")
            _remember(version_label, locale, role, control)
            return control

    _log(f"动态定位失败 role={role}")
    raise ControlLocateError(f"无法动态定位控件: {role}")


def find_search_box(version_label: str, locale: str, search_name: str):
    return find_control(SEARCH_BOX, version_label, locale, name_candidates=[search_name])


def find_chat_tab(version_label: str, locale: str, tab_names):
    return find_control(CHAT_TAB, version_label, locale, name_candidates=tab_names, max_depth=10)


def find_send_button(version_label: str, locale_name: str):
    return find_control(SEND_BUTTON, version_label, locale_name, name_candidates=[locale_name])


def find_search_results(version_label: str, locale_name: str):
    return find_control(SEARCH_RESULTS, version_label, locale_name, class_excludes=["XTableCell"], max_depth=14)


def find_session_list(version_label: str, locale_name: str):
    return find_control(SESSION_LIST, version_label, locale_name, max_depth=14)


def find_input_toolbar(version_label: str, locale_name: str):
    return find_control(INPUT_TOOLBAR, version_label, locale_name)
