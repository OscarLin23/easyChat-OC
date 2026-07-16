import re
import time
import uiautomation as auto
auto.SetGlobalSearchTimeout(1.0)

import pandas as pd
import pyperclip
import os
import pyautogui

from ctypes import *
from PIL import ImageGrab
from clipboard import setClipboardFiles
from PyQt5.QtWidgets import QApplication
from typing import List

from locator import find_search_box, find_send_button, find_search_results, find_session_list, find_input_toolbar, find_chat_tab, ControlLocateError
from selectors import SEND_BUTTON
from wechat_locale import WeChatLocale


# 鼠标移动到控件上
def move(element):
    x, y = element.GetPosition()
    auto.SetCursorPos(x, y)


# 鼠标快速点击控件
def click(element):
    x, y = element.GetPosition()
    auto.Click(x, y)


# 鼠标右键点击控件
def right_click(element):
    x, y = element.GetPosition()
    auto.RightClick(x, y)


# 鼠标快速点击两下控件
def double_click(element):
    x, y = element.GetPosition()
    auto.SetCursorPos(x, y)
    element.DoubleClick()


# 鼠标滚轮向下滑动
def wheel_down():
    auto.WheelDown()


def wheel_up():
    auto.WheelUp()


class WeChat:
    VERSION_LABEL = "微信 4.1.9.21"
    MESSAGE_MONITOR_SUPPORTED = True

    def __init__(self, path, locale="zh-CN"):
        # 微信打开路径
        self.path = path

        # 用于复制内容到剪切板
        self.app = QApplication.instance() or QApplication([])

        # 自动回复的联系人列表
        self.auto_reply_contacts = []

        # 自动回复的内容
        self.auto_reply_msg = "[自动回复]您好，我现在正在忙，稍后会主动联系您，感谢理解。"

        assert locale in WeChatLocale.getSupportedLocales()
        self.locale = locale
        self.lc = WeChatLocale(locale)

        # 搜索联系人后等待对话框弹出的时间（秒），可由GUI动态修改
        self.search_wait = 0.3

        # 微信启动快捷键，可由GUI动态修改
        self.hotkey = "{Ctrl}{Alt}w"

        # 会话尾部消息缓存：用于增量判断是否出现了真正的新消息
        self._dialog_tail_cache = {}

        # 左侧会话树快照：用于比较本轮是否出现新的未读变化
        self._session_unread_snapshot = {}

        # 挂起的未读会话：首次发现未读后会持续重试，直到成功同步一次或未读消失
        self._pending_unread_sessions = set()

        # 当前聊天消息区可见尾部缓存：仅用于中间历史消息区监控
        self._active_chat_tail_cache = {}

        # 当前聊天消息区浮层签名缓存：用于避免同一提示重复上报
        self._active_chat_prompt_cache = {}

        # 当前正在监控的聊天名：手动切换聊天时重置本轮增量判断
        self._active_chat_name = ""

        # 监听启动时是否汇总当前已有未读
        self.include_existing_unread_on_start = False

        # 左侧未读快照是否已经建立基线
        self._session_unread_initialized = False

    def reset_message_monitor_state(self):
        self._dialog_tail_cache = {}
        self._session_unread_snapshot = {}
        self._pending_unread_sessions = set()
        self._active_chat_tail_cache = {}
        self._active_chat_prompt_cache = {}
        self._active_chat_name = ""
        self._session_unread_initialized = False


    # 打开微信客户端
    def open_wechat(self):
        # 经验判断:微信的控件ClassName都以mmui开头

        # 先检查当前焦点是否已经在微信窗口上，如果是则直接返回
        now = auto.GetFocusedControl()
        if now.ClassName.startswith("mmui"):
            return

        num_trials = 5
        success = False

        for _ in range(num_trials):
            auto.SendKeys(self.hotkey)
            now = auto.GetFocusedControl()
            if now.ClassName.startswith("mmui"):
                success = True
                break

        if not success:
            raise RuntimeError("无法打开微信窗口，请检查微信是否已经打开，或者快捷键设置是否正确")


    # 获取当前聊天对象的昵称
    def get_current_name(self):
        # 打开微信，获取根窗口并通过点击获取焦点
        self.open_wechat()

        # 等待焦点锁定在微信窗口
        time.sleep(1)

        # 获取聊天窗口
        window = auto.TextControl(Depth=20)
        return window.Name

    def _find_chat_tab(self):
        tab_names = [self.lc.chats, self.lc.weixin]
        return find_chat_tab(
            version_label=self.VERSION_LABEL,
            locale=self.locale,
            tab_names=tab_names,
        )

    def _focus_chat_page(self):
        self.open_wechat()

        try:
            chat_interface = self._find_chat_tab()
            print(f"[wechat] 聊天页标签动态定位成功: name={chat_interface.Name}, class={chat_interface.ClassName}")
            click(chat_interface)
        except Exception:
            print("[wechat] 聊天页标签动态定位失败，回退按名称定位")
            for tab_name in [self.lc.chats, self.lc.weixin]:
                try:
                    chat_interface = auto.ButtonControl(Name=tab_name, ClassName="mmui::XTabBarItem")
                    click(chat_interface)
                    break
                except Exception:
                    continue
            else:
                raise

        time.sleep(0.1)

    def _safe_focus_input_area(self):
        try:
            tool_bar = find_input_toolbar(self.VERSION_LABEL, self.locale)
            print(f"[wechat] 输入工具栏动态定位成功: name={tool_bar.Name}, class={tool_bar.ClassName}")
            move(tool_bar)
            click(tool_bar)
            time.sleep(0.1)
            return True
        except ControlLocateError:
            print("[wechat] 输入工具栏动态定位失败，跳过补焦点")
        except Exception as e:
            print(f"[wechat] 输入工具栏点击失败，跳过补焦点: {e}")

        return False

    def _focus_search_box(self):
        self._focus_chat_page()

        try:
            search_box = find_search_box(self.VERSION_LABEL, self.locale, self.lc.search)
            print(f"[wechat] 搜索框动态定位成功: name={search_box.Name}, class={search_box.ClassName}")
        except ControlLocateError:
            print("[wechat] 搜索框动态定位失败，回退固定 Depth")
            search_box = auto.EditControl(Depth=14, Name=self.lc.search)

        click(search_box)

    def _get_list_children_by_depths(self, depths, min_children: int = 1):
        last_error = None
        for depth in depths:
            try:
                list_control = auto.ListControl(Depth=depth)
                children = list(list_control.GetChildren())
                if len(children) >= min_children:
                    return children
            except Exception as e:
                last_error = e

        if last_error is not None:
            raise last_error
        raise LookupError(f"未能在候选 Depth {depths} 中定位到列表控件")

    def _get_contact_result_items(self):
        try:
            list_control = find_search_results(self.VERSION_LABEL, self.locale)
            print(f"[wechat] 搜索结果列表动态定位成功: name={list_control.Name}, class={list_control.ClassName}")
            return [item for item in list_control.GetChildren() if "XTableCell" not in item.ClassName]
        except ControlLocateError:
            print("[wechat] 搜索结果列表动态定位失败，回退多 Depth 尝试")

        for depth in [4, 5, 6, 7, 8, 9, 10, 11, 12]:
            try:
                children = self._get_list_children_by_depths([depth])
                items = [item for item in children if "XTableCell" not in item.ClassName]
                if items:
                    print(f"[wechat] 搜索结果列表回退成功: Depth={depth}, count={len(items)}")
                    return items
            except Exception:
                pass

        return []

    def _get_contacts_page_items(self):
        return self._get_list_children_by_depths([7, 6, 5, 8, 9, 10, 11, 12], min_children=1)

    def _focus_contacts_page(self):
        self.open_wechat()
        click(auto.ButtonControl(Name=self.lc.contacts))
        time.sleep(0.2)

        try:
            contacts_menu = auto.ListItemControl(Depth=13, foundIndex=1)
            click(contacts_menu)
            time.sleep(0.2)
        except Exception:
            pass

        try:
            move(auto.ListItemControl(Depth=8, foundIndex=1))
        except Exception:
            try:
                items = self._get_contacts_page_items()
                if items:
                    move(items[0])
            except Exception:
                pass

    def _parse_contact_row(self, raw_name: str):
        try:
            return raw_name.rsplit(" ", maxsplit=2)
        except ValueError:
            return raw_name, "", ""

    def _safe_name(self, control) -> str:
        try:
            return (control.Name or "").strip()
        except Exception:
            return ""

    def _safe_class_name(self, control) -> str:
        try:
            return (control.ClassName or "").strip()
        except Exception:
            return ""

    def _safe_type_name(self, control) -> str:
        try:
            return (control.ControlTypeName or type(control).__name__).strip()
        except Exception:
            return type(control).__name__

    def _safe_rect(self, control):
        try:
            rect = control.BoundingRectangle
            return rect.left, rect.top, rect.right, rect.bottom
        except Exception:
            return None

    def _safe_parent(self, control):
        try:
            return control.GetParentControl()
        except Exception:
            return None

    def _rect_size(self, rect):
        if not rect:
            return 0, 0
        return max(0, rect[2] - rect[0]), max(0, rect[3] - rect[1])

    def _rect_center(self, rect):
        if not rect:
            return 0.0, 0.0
        return (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2

    def _rect_intersects(self, rect, other_rect):
        if not rect or not other_rect:
            return False
        return not (
            rect[2] <= other_rect[0]
            or rect[0] >= other_rect[2]
            or rect[3] <= other_rect[1]
            or rect[1] >= other_rect[3]
        )

    def _get_ancestor_by_class_name(self, control, class_name: str, max_hops: int = 10):
        current = control
        for _ in range(max_hops):
            if current is None:
                return None
            if self._safe_class_name(current) == class_name:
                return current
            current = self._safe_parent(current)
        return None

    def _iter_descendants(self, root, max_depth: int = 4):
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

    def _relative_position(self, rect, parent_rect):
        if not rect or not parent_rect:
            return 0.5, 0.5

        width = max(1, parent_rect[2] - parent_rect[0])
        height = max(1, parent_rect[3] - parent_rect[1])
        rel_x = (rect[0] - parent_rect[0]) / width
        rel_y = (rect[1] - parent_rect[1]) / height
        return rel_x, rel_y

    def _looks_like_session_time(self, text: str) -> bool:
        text = (text or "").strip()
        if not text:
            return False

        patterns = [
            r"^\d{1,2}:\d{2}$",
            r"^\d{1,2}/\d{1,2}$",
            r"^\d{4}/\d{1,2}/\d{1,2}$",
            r"^\d{1,2}月\d{1,2}日$",
            r"^(昨天|前天|星期[一二三四五六日天])$",
        ]
        return any(re.match(pattern, text) for pattern in patterns)

    def _looks_like_session_list(self, control, master_rect=None) -> bool:
        class_name = self._safe_class_name(control)
        type_name = self._safe_type_name(control)
        rect = self._safe_rect(control)

        if "XTableView" not in class_name and "ListControl" not in type_name:
            return False
        if not rect:
            return False

        width = rect[2] - rect[0]
        height = rect[3] - rect[1]
        if width < 200 or height < 200:
            return False

        if master_rect:
            master_width = master_rect[2] - master_rect[0]
            if rect[0] < master_rect[0] - 8 or rect[2] > master_rect[2] + 8:
                return False
            if rect[1] < master_rect[1] + 56:
                return False
            if width > master_width + 16:
                return False

        try:
            return len(list(control.GetChildren())) > 0
        except Exception:
            return False

    def _get_chat_master_view_control(self):
        for depth in [7, 8, 9, 10, 11, 12]:
            try:
                candidate = auto.GroupControl(Depth=depth, ClassName="mmui::ChatMasterView")
                if candidate.Exists(0, 0) and self._safe_rect(candidate):
                    return candidate
            except Exception:
                pass

        return None

    def _get_session_list_from_chat_master(self):
        chat_master = self._get_chat_master_view_control()
        if chat_master is None:
            raise LookupError("未能定位左侧聊天栏")

        master_rect = self._safe_rect(chat_master)
        candidates = []
        for control, _depth in self._iter_descendants(chat_master, max_depth=10):
            if not self._looks_like_session_list(control, master_rect=master_rect):
                continue

            rect = self._safe_rect(control)
            area = max(0, rect[2] - rect[0]) * max(0, rect[3] - rect[1])
            score = area
            if self._safe_name(control) == self.lc.chats:
                score += 100000
            if "XTableView" in self._safe_class_name(control):
                score += 50000
            candidates.append((score, control))

        if not candidates:
            raise LookupError("未能定位搜索栏下方的会话列表")

        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]

    def _get_session_list_control(self):
        self._focus_chat_page()

        def locate():
            try:
                return self._get_session_list_from_chat_master()
            except Exception as e:
                print(f"[wechat] 左侧聊天栏会话列表定位失败，回退通用定位: {e}")

            try:
                session_list = find_session_list(self.VERSION_LABEL, self.locale)
                print(f"[wechat] 会话列表动态定位成功: name={session_list.Name}, class={session_list.ClassName}")
                if self._looks_like_session_list(session_list):
                    return session_list
            except ControlLocateError:
                print("[wechat] 会话列表动态定位失败，回退固定 Depth")

            for depth in [6, 7, 8, 9, 10, 11, 12, 13]:
                try:
                    list_control = auto.ListControl(Depth=depth)
                    if self._looks_like_session_list(list_control):
                        return list_control
                except Exception:
                    pass

            raise LookupError("未能定位会话列表")

        try:
            return locate()
        except Exception:
            self._focus_chat_page()
            return locate()

    def _looks_like_session_item(self, control) -> bool:
        rect = self._safe_rect(control)
        class_name = self._safe_class_name(control).lower()
        type_name = self._safe_type_name(control)

        if not rect:
            return False

        width = rect[2] - rect[0]
        height = rect[3] - rect[1]
        if width < 120 or height < 36:
            return False
        if height > 220:
            return False

        if any(keyword in class_name for keyword in ["badge", "scroll", "header"]):
            return False

        return (
            "ListItemControl" in type_name
            or "Item" in self._safe_class_name(control)
            or "Cell" in self._safe_class_name(control)
            or "PaneControl" in type_name
            or "GroupControl" in type_name
        )

    def _get_session_items(self, session_list) -> List:
        candidates = []
        seen_rects = set()
        for candidate, depth in self._iter_descendants(session_list, max_depth=8):
            if depth == 0 or not self._looks_like_session_item(candidate):
                continue

            rect = self._safe_rect(candidate)
            if rect in seen_rects:
                continue

            meta = self._extract_session_meta(candidate)
            if not meta.get("name") and not meta.get("has_unread"):
                continue

            seen_rects.add(rect)
            candidates.append(candidate)

        # 同一行可能暴露多个可点子控件，保留覆盖范围最大的行容器。
        rows = {}
        for item in candidates:
            rect = self._safe_rect(item)
            if not rect:
                continue
            center_y = int((rect[1] + rect[3]) / 2)
            key = round(center_y / 8)
            area = max(0, rect[2] - rect[0]) * max(0, rect[3] - rect[1])
            old = rows.get(key)
            if old is None or area > old[0]:
                rows[key] = (area, item)

        items = [item for _area, item in rows.values()]
        items.sort(key=lambda item: self._safe_rect(item)[1] if self._safe_rect(item) else 10 ** 9)
        return items

    def _extract_unread_badge(self, control, item_rect):
        control_name = self._safe_name(control)
        class_name = self._safe_class_name(control).lower()
        type_name = self._safe_type_name(control)
        control_rect = self._safe_rect(control)
        rel_x, rel_y = self._relative_position(control_rect, item_rect)

        if "badge" in class_name:
            return True, int(control_name) if control_name.isdigit() else 0

        if control_name.isdigit() and rel_x >= 0.68 and 0.08 <= rel_y <= 0.92:
            return True, int(control_name)

        if not control_rect:
            return False, 0

        width = control_rect[2] - control_rect[0]
        height = control_rect[3] - control_rect[1]
        if (
            not control_name
            and rel_x >= 0.82
            and 0.12 <= rel_y <= 0.92
            and 6 <= width <= 28
            and 6 <= height <= 28
            and "TextControl" not in type_name
        ):
            return True, 0

        return False, 0

    def _extract_chat_session_cell_meta(self, item_name: str):
        lines = [line.strip() for line in str(item_name or "").splitlines() if line.strip()]
        if not lines:
            return None

        name = lines[0]
        unread = 0
        has_unread = False
        preview = ""
        updated_at = ""

        content_lines = lines[1:]
        if content_lines and content_lines[0] == "已置顶":
            content_lines = content_lines[1:]

        for index, line in enumerate(content_lines):
            unread_match = re.match(r"^\[(\d+)条\]\s*(.*)$", line)
            if unread_match:
                has_unread = True
                unread = max(unread, int(unread_match.group(1)))
                inline_preview = unread_match.group(2).strip()
                if inline_preview:
                    preview = inline_preview
                elif index + 1 < len(content_lines):
                    preview = content_lines[index + 1]
                continue

            if self._looks_like_session_time(line):
                updated_at = line
                continue

            if line == "消息免打扰":
                continue

            if not preview:
                preview = line

        return {
            "name": name,
            "preview": preview,
            "updated_at": updated_at,
            "has_unread": has_unread or unread > 0,
            "unread": unread if unread > 0 else (1 if has_unread else 0),
        }

    def _extract_session_meta(self, item):
        item_rect = self._safe_rect(item)
        name = ""
        preview = ""
        updated_at = ""
        unread = 0
        has_unread = False
        title_candidates = []
        preview_candidates = []
        time_candidates = []

        item_name = self._safe_name(item)
        if self._safe_class_name(item) == "mmui::ChatSessionCell":
            meta = self._extract_chat_session_cell_meta(item_name)
            if meta is not None:
                return meta

        if item_name and not item_name.isdigit() and not self._looks_like_session_time(item_name):
            title_candidates.append((80, item_name))

        for control, _depth in self._iter_descendants(item, max_depth=4):
            control_name = self._safe_name(control)

            class_name = self._safe_class_name(control)
            type_name = self._safe_type_name(control)
            control_rect = self._safe_rect(control)
            rel_x, rel_y = self._relative_position(control_rect, item_rect)

            badge_detected, badge_unread = self._extract_unread_badge(control, item_rect)
            if badge_detected:
                has_unread = True
                unread = max(unread, badge_unread)
                continue

            if not control_name:
                continue

            if self._looks_like_session_time(control_name):
                time_candidates.append((rel_y, rel_x, control_name))
                continue

            if control_name.isdigit():
                continue

            title_score = 0
            if rel_y <= 0.45:
                title_score += 40
            if rel_x <= 0.75:
                title_score += 10
            if len(control_name) <= 24:
                title_score += 10
            if "ButtonControl" in type_name or "TextControl" in type_name:
                title_score += 5
            title_candidates.append((title_score, control_name))

            preview_score = 0
            if rel_y >= 0.20:
                preview_score += 15
            if rel_y >= 0.45:
                preview_score += 20
            if rel_x <= 0.80:
                preview_score += 10
            if len(control_name) > 1:
                preview_score += 5
            preview_candidates.append((preview_score, control_name))

        if not name and title_candidates:
            title_candidates.sort(key=lambda item: item[0], reverse=True)
            name = title_candidates[0][1]

        if preview_candidates:
            preview_candidates.sort(key=lambda item: item[0], reverse=True)
            for _score, text in preview_candidates:
                if text != name and not self._looks_like_session_time(text):
                    preview = text
                    break

        if time_candidates:
            time_candidates.sort(key=lambda item: (item[0], item[1]))
            updated_at = time_candidates[0][2]

        if has_unread and unread <= 0:
            unread = 1

        return {
            "name": name,
            "preview": preview,
            "updated_at": updated_at,
            "has_unread": has_unread or unread > 0,
            "unread": unread,
        }

    def _normalize_session_state(self, meta):
        try:
            unread = int(meta.get("unread", 0))
        except (TypeError, ValueError):
            unread = 0

        return {
            "has_unread": bool(meta.get("has_unread")),
            "unread": max(0, unread),
            "preview": str(meta.get("preview", "")).strip(),
            "updated_at": str(meta.get("updated_at", "")).strip(),
        }

    def _capture_session_snapshot(self):
        session_list = self._get_session_list_control()
        snapshot = []
        seen_names = set()
        for item in self._get_session_items(session_list):
            meta = self._extract_session_meta(item)
            session_name = meta.get("name", "").strip()
            if not session_name or session_name in seen_names:
                continue
            meta["name"] = session_name
            snapshot.append(meta)
            seen_names.add(session_name)
        return snapshot

    def _get_unread_session_metas(self, snapshot: List) -> List:
        return [meta for meta in snapshot if self._normalize_session_state(meta)["has_unread"]]

    def _store_session_snapshot(self, snapshot: List):
        session_map = {}
        for meta in snapshot:
            session_name = meta.get("name", "").strip()
            if not session_name:
                continue
            session_map[session_name] = self._normalize_session_state(meta)
        self._session_unread_snapshot = session_map

    def _refresh_pending_unread_sessions(self, snapshot: List):
        current_unread_names = set()
        for meta in snapshot:
            session_name = meta.get("name", "").strip()
            if not session_name:
                continue

            current = self._normalize_session_state(meta)
            if not current["has_unread"]:
                continue

            current_unread_names.add(session_name)
            if self._has_new_unread_transition(meta) or session_name not in self._dialog_tail_cache:
                self._pending_unread_sessions.add(session_name)

        self._pending_unread_sessions.intersection_update(current_unread_names)

    def _sort_pending_sessions(self, snapshot: List):
        pending = []
        for meta in snapshot:
            session_name = meta.get("name", "").strip()
            if session_name and session_name in self._pending_unread_sessions:
                pending.append(meta)

        pending.sort(
            key=lambda meta: (
                0 if self._has_new_unread_transition(meta) else 1,
                -int(meta.get("unread", 0) or 0),
            )
        )
        return pending

    def _has_new_unread_transition(self, meta) -> bool:
        session_name = meta.get("name", "").strip()
        if not session_name:
            return False

        current = self._normalize_session_state(meta)
        if not current["has_unread"]:
            return False

        previous = self._session_unread_snapshot.get(session_name)
        if previous is None:
            return True
        if not previous.get("has_unread", False):
            return True
        if current["unread"] > int(previous.get("unread", 0)):
            return True
        if current["updated_at"] and current["updated_at"] != previous.get("updated_at", ""):
            return True
        if current["preview"] and current["preview"] != previous.get("preview", ""):
            return True
        return False

    def _normalize_monitor_text(self, text: str) -> str:
        return " ".join(str(text or "").split()).strip()

    def _build_session_badge_event(self, meta) -> dict:
        current = self._normalize_session_state(meta)
        chat_name = meta.get("name", "").strip()
        preview = current["preview"] or "有未读消息"
        updated_at = current["updated_at"]

        return {
            "source": "session_badge",
            "chat_name": chat_name,
            "name": chat_name,
            "preview": preview,
            "unread": max(1, current["unread"]) if current["has_unread"] else 0,
            "updated_at": updated_at,
            "event_key": f"session_badge::{chat_name}",
            "event_state": "|".join([
                str(max(1, current["unread"]) if current["has_unread"] else 0),
                updated_at,
                self._normalize_monitor_text(preview),
            ]),
        }

    def _open_session_unread_update(self, meta) -> dict:
        session_name = meta.get("name", "").strip()
        if not session_name:
            return None

        badge_event = self._build_session_badge_event(meta)
        unread_hint = max(1, int(badge_event.get("unread", 0) or 0))

        if not self._focus_session_by_name(session_name):
            print(f"[wechat] 未读监听无法定位会话: {session_name}")
            badge_event["opened_session"] = False
            return badge_event

        time.sleep(0.25)

        try:
            result, actual_name = self._read_active_session_updates(
                session_name,
                unread_hint=unread_hint,
                bootstrap_is_new=True,
            )
        except Exception as e:
            print(f"[wechat] 打开未读会话后读取消息失败: {session_name}: {e}")
            badge_event["opened_session"] = True
            return badge_event

        if not result:
            badge_event["chat_name"] = actual_name or session_name
            badge_event["name"] = actual_name or session_name
            badge_event["opened_session"] = True
            return badge_event

        preview = self._normalize_monitor_text(result.get("preview", "")) or badge_event["preview"]
        chat_name = (actual_name or session_name).strip() or session_name
        dialogs = result.get("dialogs", [])

        return {
            "source": "session_badge",
            "chat_name": chat_name,
            "name": chat_name,
            "preview": preview,
            "unread": unread_hint,
            "updated_at": badge_event.get("updated_at", ""),
            "dialogs": dialogs,
            "new_dialogs": dialogs,
            "auto_replied": bool(result.get("auto_replied")),
            "opened_session": True,
            "event_key": f"session_badge::{chat_name}",
            "event_state": "|".join([
                str(unread_hint),
                preview,
                str(bool(result.get("auto_replied"))),
                repr(dialogs[-3:]),
            ]),
        }

    def check_session_unread_updates(self) -> List[dict]:
        try:
            snapshot = self._capture_session_snapshot()
        except Exception as e:
            print(f"[wechat] 获取左侧会话未读快照失败: {e}")
            return []

        if not snapshot:
            print("[wechat] 左侧会话列表快照为空，本轮跳过未读比较")
            return []

        if not self._session_unread_initialized:
            self._store_session_snapshot(snapshot)
            self._session_unread_initialized = True
            if not self.include_existing_unread_on_start:
                return []

            pending_snapshot = [meta for meta in snapshot if self._normalize_session_state(meta)["has_unread"]]
        else:
            pending_snapshot = []
            for meta in snapshot:
                if not self._normalize_session_state(meta)["has_unread"]:
                    continue
                if self._has_new_unread_transition(meta):
                    pending_snapshot.append(meta)

        if not pending_snapshot:
            self._store_session_snapshot(snapshot)
            return []

        events = []
        processed_names = set()
        for meta in pending_snapshot[:12]:
            event = self._open_session_unread_update(meta)
            if event:
                events.append(event)
                processed_names.add(meta.get("name", "").strip())
                processed_names.add(str(event.get("chat_name", "")).strip())

        try:
            refreshed_snapshot = self._capture_session_snapshot()
        except Exception as e:
            print(f"[wechat] 未读会话处理后刷新快照失败: {e}")
            refreshed_snapshot = []
            for meta in snapshot:
                name = meta.get("name", "").strip()
                copied = dict(meta)
                if name in processed_names:
                    copied["has_unread"] = False
                    copied["unread"] = 0
                refreshed_snapshot.append(copied)

        self._store_session_snapshot(refreshed_snapshot)
        return events

    def _click_session_item(self, item, session_name: str) -> bool:
        rect = self._safe_rect(item)
        if not rect:
            return False

        width = max(1, rect[2] - rect[0])
        x_offset = min(max(int(width * 0.52), 120), max(1, width - 16))
        x = rect[0] + x_offset
        y = int((rect[1] + rect[3]) / 2)
        auto.Click(x, y)
        return True

    def _focus_session_by_name(self, session_name: str) -> bool:
        session_list = self._get_session_list_control()
        for item in self._get_session_items(session_list):
            meta = self._extract_session_meta(item)
            if meta.get("name") == session_name:
                return self._click_session_item(item, session_name)
        return False

    def _get_meaningful_dialogs(self, dialogs: List) -> List:
        return [item for item in dialogs if item and item[0] != "time"]

    def _update_dialog_cache(self, session_name: str, dialogs: List) -> List:
        meaningful = self._get_meaningful_dialogs(dialogs)
        self._dialog_tail_cache[session_name] = meaningful[-20:]
        return meaningful

    def _diff_dialog_cache(self, session_name: str, dialogs: List, unread_hint: int = 1, bootstrap_is_new: bool = True) -> List:
        meaningful = self._get_meaningful_dialogs(dialogs)
        old_tail = self._dialog_tail_cache.get(session_name)

        if not meaningful:
            self._dialog_tail_cache[session_name] = []
            return []

        if not old_tail:
            if bootstrap_is_new:
                take = max(1, min(len(meaningful), unread_hint if unread_hint > 0 else 1))
                new_dialogs = meaningful[-take:]
            else:
                new_dialogs = []

            self._dialog_tail_cache[session_name] = meaningful[-20:]
            return new_dialogs

        max_overlap = min(len(old_tail), len(meaningful))
        overlap_size = 0
        for size in range(max_overlap, 0, -1):
            if old_tail[-size:] == meaningful[:size]:
                overlap_size = size
                break

        if overlap_size > 0:
            new_dialogs = meaningful[overlap_size:]
        elif old_tail == meaningful:
            new_dialogs = []
        else:
            take = max(1, min(len(meaningful), unread_hint if unread_hint > 0 else 1))
            new_dialogs = meaningful[-take:]

        self._dialog_tail_cache[session_name] = meaningful[-20:]
        return new_dialogs

    def _has_incoming_dialogs(self, dialogs: List) -> bool:
        for msg_type, sender, _content in dialogs:
            if msg_type == "time":
                continue
            if sender != "我":
                return True
        return False

    def _read_active_session_updates(self, session_name: str, unread_hint: int = 1, bootstrap_is_new: bool = True):
        dialogs = self.get_dialogs(session_name, 20, search_user=False)
        actual_name = self._get_single_chat_title() or session_name
        auto_replied = False

        if actual_name != session_name and session_name in self._dialog_tail_cache and actual_name not in self._dialog_tail_cache:
            self._dialog_tail_cache[actual_name] = self._dialog_tail_cache.pop(session_name)

        new_dialogs = self._diff_dialog_cache(
            actual_name,
            dialogs,
            unread_hint=unread_hint,
            bootstrap_is_new=bootstrap_is_new,
        )

        if actual_name in self.auto_reply_contacts and new_dialogs and self._has_incoming_dialogs(new_dialogs):
            self._safe_focus_input_area()
            self.send_msg(actual_name, [], self.auto_reply_msg, search_user=False)
            auto_replied = True
            time.sleep(0.2)
            try:
                refreshed_dialogs = self.get_dialogs(actual_name, 20, search_user=False)
                self._update_dialog_cache(actual_name, refreshed_dialogs)
            except Exception:
                pass

        if not new_dialogs:
            return None, actual_name

        return {
            "name": actual_name,
            "unread": unread_hint if unread_hint > 0 else 0,
            "preview": new_dialogs[-1][2],
            "dialogs": new_dialogs,
            "auto_replied": auto_replied,
        }, actual_name

    def _read_active_session_context(self, session_name: str, dialog_count: int = 30):
        dialog_count = max(1, int(dialog_count or 1))
        dialogs = self.get_dialogs(session_name, dialog_count, search_user=False)
        actual_name = self._get_single_chat_title() or session_name
        self._update_dialog_cache(actual_name, dialogs)
        return dialogs, actual_name

    def fill_current_chat_input(self, text: str) -> bool:
        text = (text or "").strip()
        if not text:
            return False

        if not self._safe_focus_input_area():
            try:
                input_view = self._get_chat_input_view_control()
                if input_view is None:
                    return False
                click(input_view)
                time.sleep(0.1)
            except Exception:
                return False

        self.paste_text(text)
        return True

    # 防止微信长时间挂机导致掉线
    def prevent_offline(self):
        self._focus_search_box()

    # 搜索指定用户
    def get_contact(self, name) -> bool:
        self._focus_search_box()

        pyperclip.copy(name)
        auto.SendKeys("{Ctrl}v")

        # 等待客户端搜索联系人
        time.sleep(self.search_wait)

        result_items = self._get_contact_result_items()

        found = False
        for item in result_items:
            click(item)
            found = True
            break

        if not found:
            return False

        time.sleep(0.2)
        self._safe_focus_input_area()
        return True

    # 鼠标移动到发送按钮处点击发送消息
    def press_enter(self):
        # 获取发送按钮
        try:
            send_button = find_send_button(self.VERSION_LABEL, self.lc.send)
            print(f"[wechat] 发送按钮动态定位成功: name={send_button.Name}, class={send_button.ClassName}")
        except ControlLocateError:
            print("[wechat] 发送按钮动态定位失败，回退固定 Depth")
            send_button = auto.ButtonControl(Depth=21, Name=self.lc.send)
        click(send_button)

    def paste_text(self, text: str) -> None:
        """
        封装文本粘贴逻辑
        Args:
            text: 待发送文本
        """
        pyperclip.copy(text)
        # 等待粘贴
        time.sleep(0.3)
        auto.SendKeys("{Ctrl}v")

    def send_msg(self, name, at_names: List[str] = None, text: str = None, search_user: bool = True) -> bool:
        """
        搜索指定用户名的联系人发送信息, 同时可以在指定群聊中@他人（若@所有人需具备@所有人权限）
        Args:
            name:  群聊名称
            at_names: 若发送对象为群，则可以@他人（若@所有人需具备@所有人权限）
            text: 要@的人的消息
            search_user: 是否需要搜索群聊
        """
        if search_user:
            if not self.get_contact(name):
                # 联系人未找到，跳过发送
                return False

        if at_names is not None:
            # @所有列表中的人名
            for at_name in at_names:
                # 如果at_name为 "所有人" 则代表@所有人
                if at_name == "所有人":
                    auto.SendKeys("@{UP}{enter}")

                elif at_name != "":
                    auto.SendKeys(f"@{at_name}")
                    # 按下回车键确认要at的人
                    auto.SendKeys("{enter}")

        # 如果发送信息不为空，则发送信息
        if text is not None:
            self.paste_text(text)

        self.press_enter()
        return True

    # 搜索指定用户名的联系人发送文件
    def send_file(self, name: str, path: str, search_user: bool = True) -> bool:
        """
        Args:
            name: 指定用户名的名称，输入搜索框后出现的第一个人
            path: 发送文件的本地地址
            search_user: 是否需要搜索用户
        """
        if search_user:
            if not self.get_contact(name):
                return False

        # 将文件复制到剪切板
        setClipboardFiles([path])

        auto.SendKeys("{Ctrl}v")
        self.press_enter()
        return True

    # 获取所有通讯录中所有联系人
    def find_all_contacts(self) -> pd.DataFrame:
        self._focus_contacts_page()

        # 获取初始通讯录列表
        contacts = pd.DataFrame(columns=["昵称", "备注", "标签"])
        contact_set = set()
        for contact in self._get_contacts_page_items():
            # 获取用户的昵称备注以及标签。注意这种方式没有办法准确获取昵称和备注，因为微信自身的信息组织问题。
            name, note, label = self._parse_contact_row(contact.Name)
            if name not in contact_set:
                contacts = contacts._append({"昵称": name, "备注": note, "标签": label}, ignore_index=True)
                contact_set.add(name)

        # 模拟鼠标下滑一直读取通讯录列表直到无法下滑为止
        num_trial = 10
        while num_trial > 0:
            try:
                ori_len = len(contact_set)

                wheel_down()
                for contact in self._get_contacts_page_items():
                    # 获取用户的昵称备注以及标签。注意这种方式没有办法准确获取昵称和备注，因为微信自身的信息组织问题。
                    name, note, label = self._parse_contact_row(contact.Name)
                    if name not in contact_set:
                        contacts = contacts._append({"昵称": name, "备注": note, "标签": label}, ignore_index=True)
                        contact_set.add(name)

                # 如果没有新增通讯录则减少尝试次数，尝试多次后退出
                if len(contact_set) == ori_len:
                    num_trial -= 1
                # 如果有新增通讯录则重置尝试次数
                else:
                    num_trial = 10

            except Exception as e:
                print(e)
                pass

        return contacts

    # 获取所有群聊
    def find_all_groups(self) -> list:
        self._focus_contacts_page()

        # 点击最近群聊
        click(auto.ListItemControl(Depth=6, foundIndex=5))
        time.sleep(0.2)

        # 获取初始群聊列表
        groups = set()
        for i, group in enumerate(self._get_list_children_by_depths([5, 6, 7, 8, 9, 10], min_children=1)):
            # 前几个不是群聊，跳过
            if i >= 5:
                name = group.Name.rsplit("(", maxsplit=1)[0]
                groups.add(name)

        # 模拟鼠标下滑一直读取群聊列表直到无法下滑为止
        num_trial = 10
        while num_trial > 0:
            try:
                ori_len = len(groups)

                wheel_down()
                for i, group in enumerate(self._get_list_children_by_depths([5, 6, 7, 8, 9, 10], min_children=1)):
                    if i >= 5:
                        name = group.Name.split("(")[0]
                        groups.add(name)

                # 如果没有新增群聊则减少尝试次数，尝试3次后退出
                if len(groups) == ori_len:
                    num_trial -= 1
                # 如果有新增群聊则重置尝试次数
                else:
                    num_trial = 10

            except Exception as e:
                print(e)

        # 返回群聊列表
        return list(groups)

    # 检测微信是否收到新消息
    def check_new_msg(self):
        results = []

        self._focus_chat_page()

        try:
            session_snapshot = self._capture_session_snapshot()
        except Exception as e:
            print(f"[wechat] 获取会话树快照失败: {e}")
            return results

        self._refresh_pending_unread_sessions(session_snapshot)
        pending_sessions = self._sort_pending_sessions(session_snapshot)

        for meta in pending_sessions[:12]:
            session_name = meta["name"]
            unread_hint = meta.get("unread", 1)

            if not self._focus_session_by_name(session_name):
                print(f"[wechat] 无法在左侧会话树中重新定位会话: {session_name}")
                continue

            time.sleep(0.25)

            try:
                result, _actual_name = self._read_active_session_updates(
                    session_name,
                    unread_hint=unread_hint,
                    bootstrap_is_new=True,
                )
                self._pending_unread_sessions.discard(session_name)
                if result:
                    results.append(result)
            except Exception as e:
                print(f"[wechat] 读取会话新消息失败: {session_name}: {e}")

        try:
            refreshed_snapshot = self._capture_session_snapshot()
        except Exception as e:
            print(f"[wechat] 刷新会话树快照失败，沿用旧快照: {e}")
            refreshed_snapshot = session_snapshot

        self._store_session_snapshot(refreshed_snapshot)
        return results

    def clear_unread_sessions(
        self,
        max_rounds: int = 10,
        max_per_round: int = 30,
        context_dialog_count: int = 30,
        reply_callback=None,
    ) -> List[dict]:
        results = []
        max_rounds = max(1, int(max_rounds or 1))
        max_per_round = max(1, int(max_per_round or 1))
        context_dialog_count = max(1, int(context_dialog_count or 1))
        previous_remaining_names = None
        stalled_rounds = 0

        self.reset_message_monitor_state()
        self._focus_chat_page()

        for _ in range(max_rounds):
            try:
                snapshot = self._capture_session_snapshot()
            except Exception as e:
                print(f"[wechat] 获取会话树未读快照失败: {e}")
                return results

            unread_metas = self._get_unread_session_metas(snapshot)
            if not unread_metas:
                self._store_session_snapshot(snapshot)
                self._pending_unread_sessions.clear()
                return results

            opened_count = 0
            for meta in unread_metas[:max_per_round]:
                session_name = meta.get("name", "").strip()
                if not session_name:
                    continue

                event = self._build_session_badge_event(meta)
                if not self._focus_session_by_name(session_name):
                    print(f"[wechat] 清除未读时无法定位会话: {session_name}")
                    event["opened_session"] = False
                    event["cleared"] = False
                    results.append(event)
                    continue

                time.sleep(0.25)
                try:
                    context_dialogs, actual_name = self._read_active_session_context(
                        session_name,
                        dialog_count=context_dialog_count,
                    )
                except Exception as e:
                    print(f"[wechat] 清除未读后读取上下文失败: {session_name}: {e}")
                    context_dialogs = []
                    actual_name = self._get_single_chat_title() or session_name

                meaningful_context = self._get_meaningful_dialogs(context_dialogs)
                take = max(1, min(len(meaningful_context), int(event.get("unread", 1) or 1)))
                event["chat_name"] = actual_name
                event["name"] = actual_name
                event["context_dialogs"] = context_dialogs
                event["new_dialogs"] = meaningful_context[-take:] if meaningful_context else []

                if reply_callback is not None and context_dialogs:
                    try:
                        reply_text = (reply_callback(actual_name, context_dialogs) or "").strip()
                    except Exception as e:
                        print(f"[wechat] AI 生成回复失败: {actual_name}: {e}")
                        event["ai_reply_error"] = str(e)
                    else:
                        event["ai_reply"] = reply_text
                        if reply_text:
                            try:
                                event["ai_reply_filled"] = self.fill_current_chat_input(reply_text)
                            except Exception as e:
                                print(f"[wechat] AI 回复填入输入框失败: {actual_name}: {e}")
                                event["ai_reply_filled"] = False
                                event["ai_reply_error"] = str(e)

                event["opened_session"] = True
                event["cleared"] = True
                results.append(event)
                opened_count += 1

            time.sleep(0.2)

            try:
                refreshed_snapshot = self._capture_session_snapshot()
            except Exception as e:
                print(f"[wechat] 清除未读后刷新会话树快照失败: {e}")
                refreshed_snapshot = snapshot

            self._store_session_snapshot(refreshed_snapshot)
            remaining_metas = self._get_unread_session_metas(refreshed_snapshot)
            if not remaining_metas:
                self._pending_unread_sessions.clear()
                return results

            remaining_names = {meta.get("name", "").strip() for meta in remaining_metas if meta.get("name", "").strip()}
            self._pending_unread_sessions.intersection_update(remaining_names)
            if opened_count == 0 or remaining_names == previous_remaining_names:
                stalled_rounds += 1
                if stalled_rounds >= 2:
                    return results
            else:
                stalled_rounds = 0

            previous_remaining_names = remaining_names

        return results

    # 设置自动回复的联系人
    def set_auto_reply(self, contacts):
        self.auto_reply_contacts = [contact.strip() for contact in contacts if contact.strip()]

    # 自动回复
    def _auto_reply(self, element, text):
        click(element)
        pyperclip.copy(text)
        auto.SendKeys("{Ctrl}v")
        self.press_enter()

    def _get_chat_title_children(self):
        try:
            title_root = auto.GroupControl(Depth=14, ClassName="mmui::ChatTitleBarMasterView")
            return list(title_root.GetChildren())
        except Exception:
            return []

    def _get_single_chat_title(self):
        title_controls = [
            auto.TextControl(Depth=18),
            auto.TextControl(Depth=17),
            auto.TextControl(Depth=16),
        ]
        for control in title_controls:
            try:
                if control.Exists(0, 0):
                    name = (control.Name or "").strip()
                    if name and name not in [self.lc.weixin, self.lc.chats, self.lc.contacts, self.lc.search]:
                        return name
            except Exception:
                pass

        for control in self._get_chat_title_children():
            try:
                name = (control.Name or "").strip()
                if name and name not in [self.lc.weixin, self.lc.chats, self.lc.contacts, self.lc.search]:
                    return name
            except Exception:
                pass

        return ""

    def _get_chat_message_page_control(self, chat_frame=None):
        if chat_frame is None:
            chat_frame = self._get_message_list_control()

        page_control = self._get_ancestor_by_class_name(chat_frame, "mmui::ChatMessagePage", max_hops=12)
        if page_control is not None:
            return page_control

        for depth in [10, 11, 12, 13, 14, 15]:
            try:
                candidate = auto.GroupControl(Depth=depth, ClassName="mmui::ChatMessagePage")
                if candidate.Exists(0, 0):
                    return candidate
            except Exception:
                pass

        raise LookupError("未能定位聊天消息页")

    def _get_chat_input_view_control(self, chat_page=None):
        if chat_page is None:
            try:
                chat_page = self._get_chat_message_page_control()
            except Exception:
                chat_page = None

        if chat_page is not None:
            for control, _depth in self._iter_descendants(chat_page, max_depth=8):
                if self._safe_class_name(control) == "mmui::ChatInputView":
                    return control

        for depth in [13, 14, 15, 16, 17]:
            try:
                candidate = auto.GroupControl(Depth=depth, ClassName="mmui::ChatInputView")
                if candidate.Exists(0, 0):
                    return candidate
            except Exception:
                pass

        return None

    def _get_message_list_control(self):
        candidates = [
            auto.ListControl(Name=self.lc.message, ClassName="mmui::RecyclerListView", Depth=16),
            auto.ListControl(Name=self.lc.message, Depth=16),
            auto.ListControl(ClassName="mmui::RecyclerListView", Depth=16),
            auto.ListControl(Name=self.lc.message, ClassName="mmui::RecyclerListView", Depth=15),
            auto.ListControl(Name=self.lc.message, ClassName="mmui::RecyclerListView", Depth=17),
        ]

        for control in candidates:
            try:
                if control.Exists(0, 0):
                    return control
            except Exception:
                pass

        for depth in [14, 15, 16, 17, 18]:
            try:
                list_control = auto.ListControl(Depth=depth)
                if not list_control.Exists(0, 0):
                    continue
                class_name = list_control.ClassName or ""
                name = list_control.Name or ""
                if class_name == "mmui::RecyclerListView" and (name == self.lc.message or not name):
                    return list_control
            except Exception:
                pass

        raise LookupError("未能定位聊天消息列表")

    def _is_time_text(self, text: str) -> bool:
        text = (text or "").strip()
        if not text:
            return False
        return re.match(r"^\d{1,2}:\d{2}$", text) is not None

    def _get_control_extra_value(self, control, attr_name: str) -> str:
        try:
            value = getattr(control, attr_name)
            if callable(value):
                value = value()
            return (value or "").strip()
        except Exception:
            return ""

    def _get_control_text_candidates(self, control) -> List[str]:
        candidates = [
            self._safe_name(control),
            self._get_control_extra_value(control, "HelpText"),
            self._get_control_extra_value(control, "AutomationId"),
            self._get_control_extra_value(control, "LegacyIAccessibleDescription"),
            self._get_control_extra_value(control, "LegacyIAccessibleName"),
            self._get_control_extra_value(control, "Value"),
        ]

        seen = set()
        texts = []
        for candidate in candidates:
            text = (candidate or "").strip()
            if not text:
                continue
            lowered = text.lower()
            if lowered in seen:
                continue
            seen.add(lowered)
            texts.append(text)
        return texts

    def _match_prompt_keyword(self, texts: List[str]) -> str:
        keywords = [
            "新消息",
            "以下为新消息",
            "以下是新消息",
            "有新消息",
            "查看新消息",
            "回到底部",
            "回到最新消息",
            "跳转到底部",
            "new message",
            "new messages",
            "back to bottom",
            "jump to bottom",
            "latest message",
        ]

        for text in texts:
            lowered = text.lower()
            for keyword in keywords:
                if keyword.lower() in lowered:
                    return text
        return ""

    def _get_item_extra_value(self, list_item_control: auto.ListItemControl, attr_name: str) -> str:
        return self._get_control_extra_value(list_item_control, attr_name)

    def _infer_sender(self, list_item_control: auto.ListItemControl, peer_name: str) -> str:
        candidates = [
            self._get_item_extra_value(list_item_control, "HelpText"),
            self._get_item_extra_value(list_item_control, "AutomationId"),
            self._get_item_extra_value(list_item_control, "LegacyIAccessibleDescription"),
            self._get_item_extra_value(list_item_control, "LegacyIAccessibleName"),
            self._get_item_extra_value(list_item_control, "Value"),
        ]

        lowered_peer_name = (peer_name or "").strip().lower()
        for candidate in candidates:
            lowered = candidate.lower()
            if not lowered:
                continue
            if any(keyword in lowered for keyword in ["self", "myself", "outgoing", "sender=self", "from_me"]):
                return "我"
            if lowered_peer_name and lowered_peer_name in lowered:
                return peer_name
            if any(keyword in lowered for keyword in ["peer", "incoming", "sender=peer", "from_peer"]):
                return peer_name

        return ""

    def _normalize_dialog_item(self, list_item_control: auto.ListItemControl, peer_name: str):
        class_name = (list_item_control.ClassName or "").strip()
        content = (list_item_control.Name or "").strip()
        sender = self._infer_sender(list_item_control, peer_name)

        if not content:
            return None

        if class_name == "mmui::ChatTextItemView":
            msg_type = "text"
        elif class_name == "mmui::ChatItemView" and self._is_time_text(content):
            msg_type = "time"
            sender = ""
        elif class_name == "mmui::ChatBubbleReferItemView":
            msg_type = "refer"
        elif class_name == "mmui::ChatBubbleItemView":
            if content.startswith("文件"):
                msg_type = "file"
            else:
                msg_type = "bubble"
        else:
            if self._is_time_text(content):
                msg_type = "time"
                sender = ""
            elif content in ["图片", "视频", "语音", "文件"]:
                msg_type = "refer"
            else:
                msg_type = "text"

        return msg_type, sender, content

    def _detect_type(self, list_item_control: auto.ListItemControl) -> int:
        class_name = (list_item_control.ClassName or "").strip()
        content = (list_item_control.Name or "").strip()

        if class_name == "mmui::ChatTextItemView":
            return 1
        if class_name == "mmui::ChatItemView" and self._is_time_text(content):
            return 0
        if class_name == "mmui::ChatBubbleReferItemView":
            return 2
        if class_name == "mmui::ChatBubbleItemView":
            return 3
        if self._is_time_text(content):
            return 0
        return 1

    def _get_chat_frame(self, name: str):
        return self._get_message_list_control()

    def _ensure_active_chat_surface_ready(self):
        self.open_wechat()
        time.sleep(0.1)

        try:
            chat_frame = self._get_message_list_control()
        except Exception:
            self._focus_chat_page()
            time.sleep(0.1)
            chat_frame = self._get_message_list_control()

        return chat_frame

    def _get_visible_dialogs(self, chat_frame, peer_name: str) -> List:
        dialogs = []
        for item in list(chat_frame.GetChildren()):
            normalized = self._normalize_dialog_item(item, peer_name)
            if normalized is not None:
                dialogs.append(normalized)
        return dialogs

    def _get_visible_dialog_item_snapshots(self, chat_frame, peer_name: str) -> List[dict]:
        snapshots = []
        try:
            items = list(chat_frame.GetChildren())
        except Exception:
            items = []

        for item in items:
            snapshots.append({
                "class_name": self._safe_class_name(item),
                "type_name": self._safe_type_name(item),
                "name": self._safe_name(item),
                "rect": self._safe_rect(item),
                "normalized": self._normalize_dialog_item(item, peer_name),
            })

        return snapshots

    def _build_prompt_signature(self, candidate) -> str:
        if not candidate:
            return ""
        rel_x = float(candidate.get("rel_x", 0.0) or 0.0)
        rel_y = float(candidate.get("rel_y", 0.0) or 0.0)
        pos_x = "left" if rel_x < 0.34 else "right" if rel_x > 0.66 else "center"
        pos_y = "middle" if rel_y < 0.68 else "lower" if rel_y < 0.84 else "bottom"
        return "|".join([
            candidate.get("class_name", ""),
            candidate.get("type_name", ""),
            self._normalize_monitor_text(candidate.get("text", "")),
            pos_x,
            pos_y,
        ])

    def _prime_active_chat_cache(self, chat_name: str, dialogs: List, prompt_signature: str = ""):
        meaningful = self._get_meaningful_dialogs(dialogs)
        self._active_chat_tail_cache[chat_name] = meaningful[-30:]
        if prompt_signature:
            self._active_chat_prompt_cache[chat_name] = prompt_signature
        else:
            self._active_chat_prompt_cache.pop(chat_name, None)
        self._active_chat_name = chat_name

    def _diff_active_chat_tail_cache(self, chat_name: str, dialogs: List) -> List:
        meaningful = self._get_meaningful_dialogs(dialogs)
        old_tail = self._active_chat_tail_cache.get(chat_name)

        if not meaningful:
            self._active_chat_tail_cache[chat_name] = []
            return []

        if not old_tail:
            self._active_chat_tail_cache[chat_name] = meaningful[-30:]
            return []

        max_overlap = min(len(old_tail), len(meaningful))
        overlap_size = 0
        for size in range(max_overlap, 0, -1):
            if old_tail[-size:] == meaningful[:size]:
                overlap_size = size
                break

        if overlap_size <= 0:
            self._active_chat_tail_cache[chat_name] = meaningful[-30:]
            return []

        new_dialogs = meaningful[overlap_size:]
        self._active_chat_tail_cache[chat_name] = meaningful[-30:]
        return new_dialogs

    def _scan_active_chat_prompt_candidates(self, chat_page, message_rect, input_rect=None) -> List[dict]:
        if chat_page is None or not message_rect:
            return []

        message_width, message_height = self._rect_size(message_rect)
        zone_top = message_rect[1] + int(message_height * 0.55)
        zone_bottom = message_rect[3]
        if input_rect:
            zone_bottom = min(zone_bottom + 12, input_rect[1] + 8)

        zone_rect = (message_rect[0], zone_top, message_rect[2], zone_bottom)
        excluded_classes = {
            "mmui::ChatTextItemView",
            "mmui::ChatItemView",
            "mmui::ChatBubbleItemView",
            "mmui::ChatBubbleReferItemView",
            "mmui::RecyclerListView",
            "mmui::MessageView",
            "mmui::ChatInputView",
            "mmui::ChatMessagePage",
            "QSplitterHandle",
        }
        excluded_types = {"ListControl", "ThumbControl"}

        scored = []
        seen = set()
        for control, depth in self._iter_descendants(chat_page, max_depth=8):
            rect = self._safe_rect(control)
            if not rect:
                continue

            signature = (self._safe_class_name(control), self._safe_type_name(control), rect)
            if signature in seen:
                continue
            seen.add(signature)

            if not self._rect_intersects(rect, zone_rect):
                continue

            _center_x, center_y = self._rect_center(rect)
            if center_y < zone_top or center_y > zone_bottom + 20:
                continue

            class_name = self._safe_class_name(control)
            type_name = self._safe_type_name(control)
            if type_name in excluded_types:
                continue

            texts = self._get_control_text_candidates(control)
            matched_text = self._match_prompt_keyword(texts)
            if class_name in excluded_classes and not matched_text:
                continue

            width, height = self._rect_size(rect)
            rel_x, rel_y = self._relative_position(rect, message_rect)
            child_count = 0
            try:
                child_count = len(list(control.GetChildren()))
            except Exception:
                pass

            score = 0
            if matched_text:
                score += 80
            if 18 <= width <= 360:
                score += 18
            if 18 <= height <= 120:
                score += 12
            if rel_y >= 0.68:
                score += 10
            if rel_x >= 0.45:
                score += 6
            if "ButtonControl" in type_name:
                score += 18
            elif "GroupControl" in type_name or "PaneControl" in type_name:
                score += 10
            if child_count <= 6:
                score += 4
            if width > message_width * 0.85 and not matched_text:
                score -= 35
            if height > 160:
                score -= 20
            if child_count >= 18:
                score -= 20

            if not matched_text and "ButtonControl" not in type_name and "GroupControl" not in type_name and "PaneControl" not in type_name and "TextControl" not in type_name:
                continue

            if score < 25:
                continue

            scored.append({
                "score": score,
                "depth": depth,
                "class_name": class_name,
                "type_name": type_name,
                "name": self._safe_name(control),
                "text": matched_text or (texts[0] if texts else ""),
                "rect": rect,
                "rel_x": round(rel_x, 3),
                "rel_y": round(rel_y, 3),
                "child_count": child_count,
                "texts": texts,
            })

        scored.sort(
            key=lambda item: (
                0 if item["text"] else 1,
                -item["score"],
                item["rect"][1] if item["rect"] else 10 ** 9,
                item["rect"][0] if item["rect"] else 10 ** 9,
            )
        )
        return scored

    def _select_active_chat_prompt_candidate(self, candidates: List[dict]):
        if not candidates:
            return None
        return candidates[0]

    def _merge_dialog_windows(self, older_dialogs: List, newer_dialogs: List) -> List:
        if not older_dialogs:
            return list(newer_dialogs)
        if not newer_dialogs:
            return list(older_dialogs)

        max_overlap = min(len(older_dialogs), len(newer_dialogs))
        for overlap_size in range(max_overlap, 0, -1):
            if older_dialogs[-overlap_size:] == newer_dialogs[:overlap_size]:
                return older_dialogs[:-overlap_size] + newer_dialogs

        return older_dialogs + newer_dialogs

    def _scroll_chat_frame(self, chat_frame, direction: str, ticks: int = 3) -> None:
        try:
            move(chat_frame)
        except Exception:
            pass

        wheel = wheel_up if direction == "up" else wheel_down
        for _ in range(ticks):
            wheel()
            time.sleep(0.08)

    def _collect_dialog_history(self, chat_frame, peer_name: str, dialogs: List, target_count: int) -> List:
        if target_count <= 0 or len(dialogs) >= target_count:
            return dialogs

        collected = list(dialogs)
        stalled_rounds = 0
        max_rounds = min(max(target_count * 2, 12), 80)

        for _ in range(max_rounds):
            if len(collected) >= target_count:
                break

            before = self._get_visible_dialogs(chat_frame, peer_name)
            self._scroll_chat_frame(chat_frame, "up")
            time.sleep(0.15)
            after = self._get_visible_dialogs(chat_frame, peer_name)

            if not after or after == before:
                stalled_rounds += 1
                if stalled_rounds >= 2:
                    break
                continue

            merged = self._merge_dialog_windows(after, collected)
            if merged == collected:
                stalled_rounds += 1
                if stalled_rounds >= 2:
                    break
                continue

            collected = merged
            stalled_rounds = 0

        return collected

    def _restore_chat_frame(self, chat_frame, peer_name: str, expected_tail: List) -> None:
        if not expected_tail:
            return

        stalled_rounds = 0
        for _ in range(40):
            current = self._get_visible_dialogs(chat_frame, peer_name)
            if len(current) >= len(expected_tail) and current[-len(expected_tail):] == expected_tail:
                return

            before = current
            self._scroll_chat_frame(chat_frame, "down")
            time.sleep(0.1)
            after = self._get_visible_dialogs(chat_frame, peer_name)

            if not after or after == before:
                stalled_rounds += 1
                if stalled_rounds >= 3:
                    return
            else:
                stalled_rounds = 0

    def inspect_active_chat_surface(self):
        chat_frame = self._ensure_active_chat_surface_ready()
        chat_name = self._get_single_chat_title() or self.get_current_name()
        chat_page = self._get_chat_message_page_control(chat_frame=chat_frame)
        input_view = self._get_chat_input_view_control(chat_page=chat_page)
        visible_dialogs = self._get_visible_dialogs(chat_frame, chat_name)
        visible_items = self._get_visible_dialog_item_snapshots(chat_frame, chat_name)
        prompt_candidates = self._scan_active_chat_prompt_candidates(
            chat_page,
            self._safe_rect(chat_frame),
            self._safe_rect(input_view),
        )
        selected_prompt = self._select_active_chat_prompt_candidate(prompt_candidates)

        return {
            "chat_name": chat_name,
            "message_list": {
                "class_name": self._safe_class_name(chat_frame),
                "type_name": self._safe_type_name(chat_frame),
                "name": self._safe_name(chat_frame),
                "rect": self._safe_rect(chat_frame),
            },
            "chat_page_rect": self._safe_rect(chat_page),
            "input_rect": self._safe_rect(input_view) if input_view is not None else None,
            "visible_dialogs": visible_dialogs,
            "visible_items": visible_items,
            "floating_prompt": selected_prompt is not None,
            "prompt_text": selected_prompt.get("text", "") if selected_prompt else "",
            "prompt_signature": self._build_prompt_signature(selected_prompt),
            "prompt_candidates": prompt_candidates,
        }

    def check_active_chat_updates(self):
        try:
            chat_frame = self._ensure_active_chat_surface_ready()
            chat_name = self._get_single_chat_title() or self.get_current_name()
            chat_page = self._get_chat_message_page_control(chat_frame=chat_frame)
            input_view = self._get_chat_input_view_control(chat_page=chat_page)
            visible_dialogs = self._get_visible_dialogs(chat_frame, chat_name)

            prompt_candidates = self._scan_active_chat_prompt_candidates(
                chat_page,
                self._safe_rect(chat_frame),
                self._safe_rect(input_view),
            )
            selected_prompt = self._select_active_chat_prompt_candidate(prompt_candidates)
            prompt_signature = self._build_prompt_signature(selected_prompt)

            if chat_name != self._active_chat_name or chat_name not in self._active_chat_tail_cache:
                self._prime_active_chat_cache(chat_name, visible_dialogs, prompt_signature=prompt_signature)
                return []

            new_dialogs = self._diff_active_chat_tail_cache(chat_name, visible_dialogs)
            last_prompt_signature = self._active_chat_prompt_cache.get(chat_name, "")
            floating_prompt = bool(selected_prompt) and prompt_signature != last_prompt_signature

            if selected_prompt is not None:
                self._active_chat_prompt_cache[chat_name] = prompt_signature
            else:
                self._active_chat_prompt_cache.pop(chat_name, None)

            auto_replied = False
            if chat_name in self.auto_reply_contacts and new_dialogs and self._has_incoming_dialogs(new_dialogs):
                self.send_msg(chat_name, [], self.auto_reply_msg, search_user=False)
                auto_replied = True
                time.sleep(0.2)
                try:
                    refreshed_frame = self._get_message_list_control()
                    visible_dialogs = self._get_visible_dialogs(refreshed_frame, chat_name)
                    self._active_chat_tail_cache[chat_name] = self._get_meaningful_dialogs(visible_dialogs)[-30:]
                except Exception:
                    pass

            events = []
            if new_dialogs:
                preview = self._normalize_monitor_text(new_dialogs[-1][2]) or "收到新消息"
                events.append({
                    "source": "active_tail",
                    "chat_name": chat_name,
                    "name": chat_name,
                    "new_dialogs": new_dialogs,
                    "tail_changed": True,
                    "floating_prompt": False,
                    "prompt_text": "",
                    "visible_dialogs": visible_dialogs,
                    "preview": preview,
                    "unread": len(new_dialogs),
                    "auto_replied": auto_replied,
                    "event_key": f"active_tail::{chat_name}",
                    "event_state": repr(new_dialogs[-3:]),
                })

            if floating_prompt:
                prompt_text = self._normalize_monitor_text(selected_prompt.get("text", "")) if selected_prompt else ""
                events.append({
                    "source": "active_floating_prompt",
                    "chat_name": chat_name,
                    "name": chat_name,
                    "new_dialogs": [],
                    "tail_changed": False,
                    "floating_prompt": True,
                    "prompt_text": prompt_text,
                    "visible_dialogs": visible_dialogs,
                    "preview": prompt_text or "检测到新消息提示",
                    "unread": 0,
                    "auto_replied": auto_replied,
                    "event_key": f"active_floating_prompt::{chat_name}",
                    "event_state": prompt_signature,
                })

            return events
        except Exception as e:
            print(f"[wechat] 读取当前聊天消息区失败: {e}")
            return []

    def check_message_updates(self) -> List[dict]:
        events = []
        seen = set()

        for checker in (self.check_session_unread_updates, self.check_active_chat_updates):
            try:
                current_events = checker() or []
            except Exception as e:
                print(f"[wechat] 新消息监听子任务失败: {checker.__name__}: {e}")
                continue

            for item in current_events:
                event_key = item.get("event_key", "")
                event_state = item.get("event_state", "")
                signature = (event_key, event_state)
                if signature in seen:
                    continue
                seen.add(signature)
                events.append(item)

        return events

    def save_dialog_pictures(self, name: str, num: int, save_dir: str) -> None:
        raise NotImplementedError("该方法尚未适配新版微信")

    def get_dialogs(self, name: str, n_msg: int, search_user: bool = True) -> List:
        if search_user:
            if not self.get_contact(name):
                return []
        else:
            self.open_wechat()

        time.sleep(0.3)

        peer_name = self._get_single_chat_title() or name or self.get_current_name()
        chat_frame = self._get_chat_frame(peer_name)
        dialogs = self._get_visible_dialogs(chat_frame, peer_name)

        if n_msg > 0 and len(dialogs) < n_msg:
            initial_tail = dialogs[-min(3, len(dialogs)):]
            try:
                dialogs = self._collect_dialog_history(chat_frame, peer_name, dialogs, n_msg)
            finally:
                self._restore_chat_frame(chat_frame, peer_name, initial_tail)

        if n_msg > 0:
            dialogs = dialogs[-n_msg:]

        return dialogs

    def get_dialogs_by_time_blocks(self, name: str, n_time_blocks: int, search_user: bool = True) -> List[List]:
        dialogs = self.get_dialogs(name, 200, search_user=search_user)
        if not dialogs:
            return []

        blocks = []
        current_block = []

        for item in dialogs:
            msg_type, sender, content = item
            if msg_type == "time":
                if current_block:
                    blocks.append(current_block)
                current_block = [item]
            else:
                current_block.append(item)

        if current_block:
            blocks.append(current_block)

        if n_time_blocks > 0:
            return blocks[-n_time_blocks:]
        return blocks


if __name__ == '__main__':
    print("请手动取消注释需要调试的代码后再运行该版本文件。")
    # path = r"D:\Program Files (x86)\Tencent\Weixin\Weixin.exe"
    # wechat = WeChat(path, locale="zh-CN")
    # print(wechat.get_current_name())
    # groups = wechat.find_all_groups()
    # contacts = wechat.find_all_contacts()
