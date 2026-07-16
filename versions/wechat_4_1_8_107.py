import time
import uiautomation as auto
import pandas as pd
import pyperclip
import os
import pyautogui

from ctypes import *
from PIL import ImageGrab
from clipboard import setClipboardFiles
from PyQt5.QtWidgets import QApplication
from typing import List

from locator import find_control, find_search_box, find_send_button, find_search_results, find_chat_tab, ControlLocateError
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


class WeChat:
    VERSION_LABEL = "微信 4.1.8.107"
    MESSAGE_MONITOR_SUPPORTED = False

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

    # 打开微信客户端
    def open_wechat(self):
        # 经验判断:微信的控件ClassName都以mmui开头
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

    def get_current_name(self):
        self.open_wechat()
        time.sleep(1)
        window = auto.TextControl(Depth=20)
        return window.Name

    def _find_chat_tab(self):
        tab_names = [self.lc.chats, self.lc.weixin]
        return find_chat_tab(
            version_label=self.VERSION_LABEL,
            locale=self.locale,
            tab_names=tab_names,
        )

    def _focus_search_box(self):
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

        try:
            search_box = find_search_box(self.VERSION_LABEL, self.locale, self.lc.search)
            print(f"[wechat] 搜索框动态定位成功: name={search_box.Name}, class={search_box.ClassName}")
        except ControlLocateError:
            print("[wechat] 搜索框动态定位失败，回退固定 Depth")
            search_box = auto.EditControl(Depth=15, Name=self.lc.search)

        click(search_box)

    def prevent_offline(self):
        self._focus_search_box()

    def get_contact(self, name) -> bool:
        self._focus_search_box()

        pyperclip.copy(name)
        auto.SendKeys("{Ctrl}v")
        time.sleep(self.search_wait)

        try:
            list_control = find_search_results(self.VERSION_LABEL, self.locale)
            print(f"[wechat] 搜索结果列表动态定位成功: name={list_control.Name}, class={list_control.ClassName}")
        except ControlLocateError:
            print("[wechat] 搜索结果列表动态定位失败，回退固定 Depth")
            list_control = auto.ListControl(Depth=4)

        found = False
        for item in list_control.GetChildren():
            if "XTableCell" not in item.ClassName:
                click(item)
                found = True
                break

        if not found:
            return False

        time.sleep(0.2)
        return True

    def press_enter(self):
        try:
            send_button = find_send_button(self.VERSION_LABEL, self.lc.send)
            print(f"[wechat] 发送按钮动态定位成功: name={send_button.Name}, class={send_button.ClassName}")
        except ControlLocateError:
            print("[wechat] 发送按钮动态定位失败，回退固定 Depth")
            send_button = auto.ButtonControl(Depth=20, Name=self.lc.send)
        click(send_button)

    def paste_text(self, text: str) -> None:
        pyperclip.copy(text)
        time.sleep(0.3)
        auto.SendKeys("{Ctrl}v")

    def send_msg(self, name, at_names: List[str] = None, text: str = None, search_user: bool = True) -> bool:
        if search_user:
            if not self.get_contact(name):
                return False

        if at_names is not None:
            for at_name in at_names:
                if at_name == "所有人":
                    auto.SendKeys("@{UP}{enter}")
                elif at_name != "":
                    auto.SendKeys(f"@{at_name}")
                    auto.SendKeys("{enter}")

        if text is not None:
            self.paste_text(text)

        self.press_enter()
        return True

    def send_file(self, name: str, path: str, search_user: bool = True) -> bool:
        if search_user:
            if not self.get_contact(name):
                return False

        setClipboardFiles([path])
        auto.SendKeys("{Ctrl}v")
        self.press_enter()
        return True

    def find_all_contacts(self) -> pd.DataFrame:
        self.open_wechat()
        click(auto.ButtonControl(Name=self.lc.contacts))
        contacts_menu = auto.ListItemControl(Depth=14, foundIndex=1)
        click(contacts_menu)
        move(auto.ListItemControl(Depth=8, foundIndex=1))

        contacts = pd.DataFrame(columns=["昵称", "备注", "标签"])
        contact_set = set()
        for contact in auto.ListControl(Depth=7).GetChildren():
            name, note, label = contact.Name.rsplit(" ", maxsplit=2)
            if name not in contact_set:
                contacts = contacts._append({"昵称": name, "备注": note, "标签": label}, ignore_index=True)
                contact_set.add(name)

        num_trial = 10
        while num_trial > 0:
            ori_len = len(contact_set)
            wheel_down()
            for contact in auto.ListControl(Depth=7).GetChildren():
                name, note, label = contact.Name.rsplit(" ", maxsplit=2)
                if name not in contact_set:
                    contacts = contacts._append({"昵称": name, "备注": note, "标签": label}, ignore_index=True)
                    contact_set.add(name)

            if len(contact_set) == ori_len:
                num_trial -= 1
            else:
                num_trial = 10

        return contacts

    def find_all_groups(self) -> list:
        self.open_wechat()
        click(auto.ButtonControl(Name=self.lc.contacts))
        contacts_menu = auto.ListItemControl(Depth=14, foundIndex=1)
        click(contacts_menu)
        click(auto.ListItemControl(Depth=6, foundIndex=5))

        groups = set()
        for i, group in enumerate(auto.ListControl(Depth=5).GetChildren()):
            if i >= 5:
                name = group.Name.rsplit("(", maxsplit=1)[0]
                groups.add(name)

        num_trial = 10
        while num_trial > 0:
            ori_len = len(groups)
            wheel_down()
            for i, group in enumerate(auto.ListControl(Depth=5).GetChildren()):
                if i >= 5:
                    name = group.Name.split("(")[0]
                    groups.add(name)

            if len(groups) == ori_len:
                num_trial -= 1
            else:
                num_trial = 10

        return list(groups)

    def check_new_msg(self):
        raise NotImplementedError("该方法尚未适配新版微信")

    def check_message_updates(self):
        raise NotImplementedError("当前版本仅支持微信 4.1.9.21 的全局未读与当前聊天监听")

    def clear_unread_sessions(
        self,
        max_rounds: int = 10,
        max_per_round: int = 30,
        context_dialog_count: int = 30,
        reply_callback=None,
    ) -> List[dict]:
        raise NotImplementedError("当前版本暂不支持清除左侧未读会话")

    def set_auto_reply(self, contacts):
        self.auto_reply_contacts = contacts

    def _auto_reply(self, element, text):
        click(element)
        pyperclip.copy(text)
        auto.SendKeys("{Ctrl}v")
        self.press_enter()

    def _detect_type(self, list_item_control: auto.ListItemControl) -> int:
        raise NotImplementedError("该方法尚未适配新版微信")

    def _get_chat_frame(self, name: str):
        raise NotImplementedError("该方法尚未适配新版微信")

    def save_dialog_pictures(self, name: str, num: int, save_dir: str) -> None:
        raise NotImplementedError("该方法尚未适配新版微信")

    def get_dialogs(self, name: str, n_msg: int, search_user: bool = True) -> List:
        raise NotImplementedError("该方法尚未适配新版微信")

    def get_dialogs_by_time_blocks(self, name: str, n_time_blocks: int, search_user: bool = True) -> List[List]:
        raise NotImplementedError("该方法尚未适配新版微信")


if __name__ == '__main__':
    print("请手动取消注释需要调试的代码后再运行该版本文件。")
    # path = r"D:\Program Files (x86)\Tencent\Weixin\Weixin.exe"
    # wechat = WeChat(path, locale="zh-CN")
    # print(wechat.get_current_name())
    # groups = wechat.find_all_groups()
    # contacts = wechat.find_all_contacts()
