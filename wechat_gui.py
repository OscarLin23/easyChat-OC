import sys
import time
import os
import itertools
import json
import importlib
import shutil
import threading

import keyboard
from PyQt5.QtWidgets import *
from PyQt5.QtCore import *
from PyQt5.QtGui import *
from module import *
from wechat_locale import WeChatLocale
from versions import VERSIONS, get_version_labels, get_default_version
from ai_reply import generate_reply, AIReplyError, DEFAULT_SYSTEM_PROMPT


SUPPORTED_LANGUAGES = {"zh-CN", "zh-TW", "en-US"}
AI_SETTING_KEYS = (
    "ai_api_base",
    "ai_api_key",
    "ai_model",
    "ai_system_prompt",
    "ai_auto_add_to_messages",
)
AI_CONTEXT_DIALOG_COUNT = 30


def _load_wechat_class(version_label: str):
    """根据版本标签动态加载对应的 WeChat class"""
    module_path = VERSIONS[version_label]
    module = importlib.import_module(module_path)
    return module.WeChat


def get_default_config():
    return {
        "settings": {
            "wechat_path": "",
            "send_interval": 0,
            "search_wait": 0.3,
            "system_version": get_default_version(),
            "language": "zh-CN",
            "wechat_hotkey": "{Ctrl}{Alt}w",
            "ai_api_base": "",
            "ai_api_key": "",
            "ai_model": "",
            "ai_system_prompt": DEFAULT_SYSTEM_PROMPT,
            "ai_auto_add_to_messages": False,
        },
        "contacts": [],
        "messages": [],
        "schedules": [],
    }


def normalize_config(config):
    default_config = get_default_config()
    normalized = {
        "settings": default_config["settings"].copy(),
        "contacts": [],
        "messages": [],
        "schedules": [],
    }

    if isinstance(config, dict):
        settings = config.get("settings")
        if isinstance(settings, dict):
            for key in normalized["settings"]:
                if key in settings:
                    normalized["settings"][key] = settings[key]

        for key in ("contacts", "messages", "schedules"):
            value = config.get(key)
            if isinstance(value, list):
                normalized[key] = value

    if normalized["settings"]["system_version"] not in VERSIONS:
        normalized["settings"]["system_version"] = get_default_version()

    if normalized["settings"]["language"] not in SUPPORTED_LANGUAGES:
        normalized["settings"]["language"] = default_config["settings"]["language"]

    try:
        normalized["settings"]["send_interval"] = int(normalized["settings"].get("send_interval", 0))
    except (TypeError, ValueError):
        normalized["settings"]["send_interval"] = default_config["settings"]["send_interval"]

    try:
        normalized["settings"]["search_wait"] = float(normalized["settings"].get("search_wait", 0.3))
    except (TypeError, ValueError):
        normalized["settings"]["search_wait"] = default_config["settings"]["search_wait"]

    normalized["settings"]["ai_auto_add_to_messages"] = bool(normalized["settings"].get("ai_auto_add_to_messages", False))

    for key in (
        "wechat_path",
        "wechat_hotkey",
        "ai_api_base",
        "ai_api_key",
        "ai_model",
        "ai_system_prompt",
    ):
        value = normalized["settings"].get(key)
        if not isinstance(value, str):
            normalized["settings"][key] = default_config["settings"][key]

    return normalized


class WechatGUI(QWidget):

    def __init__(self):
        super().__init__()

        # 读取之前保存的配置文件，如果没有则新建一个
        self.config_path = "wechat_config.json"
        self.config_warning = None
        self.config = self.load_config()

        version_label = self.config["settings"].get("system_version", get_default_version())
        WeChat = _load_wechat_class(version_label)
        self.wechat = WeChat(
            path=self.config["settings"]["wechat_path"],
            locale=self.config["settings"]["language"],
        )
        self.wechat.search_wait = self.config["settings"].get("search_wait", 0.3)
        self.wechat.hotkey = self.config["settings"].get("wechat_hotkey", "{Ctrl}{Alt}w")
        self.wechat_lock = threading.RLock()
        self.clock = ClockThread()
        # 连接定时任务错误信号到弹窗函数
        self.clock.error_signal.connect(self.show_clock_error)

        # 发消息的用户列表
        self.contacts = []

        # 初始化图形界面
        self.initUI()

        # 判断全局热键是否被按下
        self.hotkey_pressed = False
        keyboard.add_hotkey('ctrl+alt+q', self.hotkey_press)

        # 自动打开提示
        self.show_wechat_update_notice()

        if self.config_warning:
            QMessageBox.warning(self, "配置文件提示", self.config_warning)

    def load_config(self):
        default_config = get_default_config()

        if not os.path.exists(self.config_path):
            self.save_config(default_config)
            return default_config

        try:
            with open(self.config_path, "r", encoding="utf-8") as r:
                config = json.load(r)
        except (json.JSONDecodeError, OSError) as e:
            backup_path = self.config_path.replace(".json", ".bad.json")
            try:
                shutil.move(self.config_path, backup_path)
            except OSError:
                backup_path = None

            config = default_config
            self.save_config(config)
            if backup_path:
                self.config_warning = f"配置文件读取失败，原文件已备份为：{backup_path}\n错误信息：{e}"
            else:
                self.config_warning = f"配置文件读取失败，已恢复默认配置。\n错误信息：{e}"
            return config

        normalized = normalize_config(config)
        if normalized != config:
            self.save_config(normalized)
        return normalized

    # 根据当前配置重新实例化 self.wechat，并更新 clock 引用
    def _reinit_wechat(self):
        version_label = self.config["settings"].get("system_version", get_default_version())
        WeChat = _load_wechat_class(version_label)
        self.wechat = WeChat(
            path=self.config["settings"]["wechat_path"],
            locale=self.config["settings"]["language"],
        )
        self.wechat.search_wait = self.config["settings"].get("search_wait", 0.3)
        self.wechat.hotkey = self.config["settings"].get("wechat_hotkey", "{Ctrl}{Alt}w")
        # prevent_func 持有的是绑定方法引用，版本切换后必须重新绑定
        if hasattr(self, "clock"):
            self.clock.prevent_func = self._prevent_offline_with_lock

    # 显示微信打开方式变更提示
    def show_wechat_open_notice(self):
        msg_box = QMessageBox(self)
        msg_box.setIcon(QMessageBox.Information)
        msg_box.setWindowTitle("重要提示")
        msg_box.setText("更新说明")
        msg_box.setInformativeText(
            "由于微信版本更新，我们现在使用微信内置的快捷键来打开/隐藏微信窗口，请确保你的微信打开快捷键为Ctrl+Alt+w。具体查看方式为“设置”->“快捷键”->“显示/隐藏窗口”\n\n"
            "⚠️ 注意事项：\n"
            "• 如果微信已经打开且在前台，再次按快捷键会导致微信窗口被隐藏\n"
            "• 为避免此问题，建议在使用定时发送功能前，先手动关闭或最小化微信窗口\n"
            "• 这样可以确保程序能够正常打开微信并发送消息\n\n"
        )
        msg_box.setStandardButtons(QMessageBox.Ok)
        msg_box.exec_()

    def show_wechat_update_notice(self):
        msg_box = QMessageBox(self)
        msg_box.setIcon(QMessageBox.Information)
        msg_box.setWindowTitle("重要提示")
        msg_box.setText("使用说明")
        msg_box.setInformativeText(
            "为了确保程序能正常运行,请务必先打开电脑的讲述人模式，然后重启微信.在确认程序可以运行后，关闭讲述人模式即可.\n"
            "注意，判断讲述人模式是否起效可以尝试点击微信内部的各个按钮，查看讲述人模式的方框是否能够在内部显示，如果可以则说明起效了。"
        )
        msg_box.setStandardButtons(QMessageBox.Ok)
        msg_box.exec_()

    # 保存当前的配置
    def save_config(self, config=None):
        if config is not None:
            self.config = config
        with open(self.config_path, "w", encoding="utf8") as w:
            json.dump(self.config, w, indent=4, ensure_ascii=False)

    def hotkey_press(self):
        print("hotkey pressed")
        self.hotkey_pressed = True

    def get_ai_settings(self):
        return {key: self.config["settings"].get(key, get_default_config()["settings"][key]) for key in AI_SETTING_KEYS}

    def _format_dialogs_for_context(self, dialogs):
        lines = []
        for item in dialogs:
            if len(item) >= 3:
                msg_type, sender, content = item
                if sender:
                    lines.append(f"[{msg_type}] {sender}: {content}")
                else:
                    lines.append(f"[{msg_type}] {content}")
        return "\n".join(lines)

    def _generate_ai_reply_for_dialogs(self, chat_name, dialogs):
        context = self._format_dialogs_for_context(dialogs).strip()
        if chat_name:
            context = f"当前会话：{chat_name}\n{context}"

        settings = self.get_ai_settings()
        return generate_reply(
            api_base=settings["ai_api_base"],
            api_key=settings["ai_api_key"],
            model=settings["ai_model"],
            context=context,
            system_prompt=settings["ai_system_prompt"],
        )

    # 显示定时任务错误弹窗
    def show_clock_error(self, error_msg):
        """当定时任务执行出错时显示弹窗提示用户"""
        # 更新界面状态为未开始
        self.clock_info.setStyleSheet("color:black")
        self.clock_info.setText("定时发送（目前未开始）")
        # 弹出错误提示
        QMessageBox.critical(self, "定时任务执行错误", error_msg)

    def _prevent_offline_with_lock(self):
        with self.wechat_lock:
            self.wechat.prevent_offline()

    def _clear_unread_sessions_with_lock(self):
        clear_func = getattr(self.wechat, "clear_unread_sessions", None)
        if not callable(clear_func):
            QMessageBox.information(self, "暂未支持", "当前微信版本暂不支持清除左侧未读会话。")
            return

        reply = QMessageBox.question(
            self,
            "确认清除未读",
            "该操作会主动打开左侧未读会话，读取上下文，调用 AI 生成回复并填入聊天输入框，但不会自动发送。是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        try:
            with self.wechat_lock:
                events = clear_func(
                    context_dialog_count=AI_CONTEXT_DIALOG_COUNT,
                    reply_callback=self._generate_ai_reply_for_dialogs,
                )
        except NotImplementedError as e:
            QMessageBox.information(self, "暂未支持", str(e))
            return
        except Exception as e:
            QMessageBox.warning(self, "清除失败", f"清除未读会话失败：{e}")
            return

        cleared_count = sum(1 for item in events if item.get("cleared"))
        failed_count = sum(1 for item in events if item.get("opened_session") is False)
        context_events = [item for item in events if item.get("context_dialogs")]
        reply_events = [item for item in events if item.get("ai_reply")]
        filled_count = sum(1 for item in reply_events if item.get("ai_reply_filled"))
        reply_failed_count = sum(1 for item in events if item.get("ai_reply_error"))
        first_reply_error = next((item.get("ai_reply_error") for item in events if item.get("ai_reply_error")), "")
        if cleared_count:
            message = f"已尝试清除 {cleared_count} 个未读会话。"
            if failed_count:
                message += f"\n其中 {failed_count} 个会话未能定位。"
            if context_events:
                message += f"\n已读取 {len(context_events)} 个会话的聊天上下文。"
                if hasattr(self, "ai_context_input"):
                    sections = []
                    for item in context_events:
                        chat_name = item.get("chat_name") or item.get("name") or "未知会话"
                        context = self._format_dialogs_for_context(item.get("context_dialogs") or [])
                        if context:
                            sections.append(f"【{chat_name}】\n{context}")
                    if sections:
                        self.ai_context_input.setPlainText("\n\n".join(sections))
                        message += "\n上下文已填入 AI 聊天上下文框。"
            if reply_events:
                message += f"\n已生成 {len(reply_events)} 条 AI 回复，{filled_count} 条已填入微信聊天输入框。"
                if hasattr(self, "ai_reply_result"):
                    sections = []
                    for item in reply_events:
                        chat_name = item.get("chat_name") or item.get("name") or "未知会话"
                        sections.append(f"【{chat_name}】\n{item.get('ai_reply', '')}")
                    self.ai_reply_result.setPlainText("\n\n".join(sections))
            if reply_failed_count:
                message += f"\n其中 {reply_failed_count} 个会话 AI 生成或填入失败。"
                if first_reply_error:
                    message += f"\n首个错误：{first_reply_error}"
            QMessageBox.information(self, "清除完成", message)
        else:
            QMessageBox.information(self, "没有未读", "未发现可清除的左侧未读会话。")

    def open_ai_settings_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("AI 回复设置")
        dialog.setMinimumWidth(560)
        layout = QVBoxLayout()

        settings = self.get_ai_settings()
        fields = {}

        rows = [
            ("API Base URL", "ai_api_base"),
            ("API Key", "ai_api_key"),
            ("Model", "ai_model"),
        ]

        for label_text, key in rows:
            row = QHBoxLayout()
            label = QLabel(label_text)
            edit = QLineEdit()
            edit.setText(settings[key])
            if key == "ai_api_key":
                edit.setEchoMode(QLineEdit.Password)
            row.addWidget(label)
            row.addWidget(edit)
            layout.addLayout(row)
            fields[key] = edit

        layout.addWidget(QLabel("系统提示词"))
        prompt_edit = QTextEdit()
        prompt_edit.setPlainText(settings["ai_system_prompt"])
        prompt_edit.setMinimumHeight(120)
        layout.addWidget(prompt_edit)
        fields["ai_system_prompt"] = prompt_edit

        auto_add_checkbox = QCheckBox("生成后自动加入待发送内容")
        auto_add_checkbox.setChecked(settings["ai_auto_add_to_messages"])
        layout.addWidget(auto_add_checkbox)

        button_layout = QHBoxLayout()
        ok_btn = QPushButton("保存")
        cancel_btn = QPushButton("取消")

        def on_ok():
            self.config["settings"]["ai_api_base"] = fields["ai_api_base"].text().strip()
            self.config["settings"]["ai_api_key"] = fields["ai_api_key"].text().strip()
            self.config["settings"]["ai_model"] = fields["ai_model"].text().strip()
            self.config["settings"]["ai_system_prompt"] = fields["ai_system_prompt"].toPlainText().strip() or DEFAULT_SYSTEM_PROMPT
            self.config["settings"]["ai_auto_add_to_messages"] = auto_add_checkbox.isChecked()
            self.save_config()
            if hasattr(self, "ai_auto_add_checkbox"):
                self.ai_auto_add_checkbox.setChecked(self.config["settings"]["ai_auto_add_to_messages"])
            dialog.accept()

        ok_btn.clicked.connect(on_ok)
        cancel_btn.clicked.connect(dialog.reject)
        button_layout.addStretch()
        button_layout.addWidget(ok_btn)
        button_layout.addWidget(cancel_btn)
        layout.addLayout(button_layout)

        dialog.setLayout(layout)
        dialog.exec_()

    # 选择用户界面的初始化
    def init_choose_contacts(self):
        # 在联系人有变化后更新配置文件
        def update_contacts():
            contacts = []
            for i in range(self.contacts_view.count()):
                contacts.append(self.contacts_view.item(i).text())

            self.config["contacts"] = contacts
            self.save_config()

        # 读取联系人列表并保存
        def save_contacts():
            # 先弹出一个提示词告诉用户这个提取并不保证可靠，因为微信组织信息的方式本身就有歧义
            QMessageBox.information(self, "注意", "提取联系人列表功能并不保证完全可靠，因为微信组织信息的方式本身就有歧义。"
                                                  "如果想要提取更可靠，请不需要在给用户的备注和设置的分组标签里面加空格。")

            path = QFileDialog.getSaveFileName(self, "保存联系人列表", "contacts.csv", "表格文件(*.csv)")[0]
            if not path == "":
                contacts = self.wechat.find_all_contacts()
                contacts.to_csv(path, index=False, encoding='utf_8_sig')

                QMessageBox.information(self, "保存成功", "联系人列表保存成功！")

        # 保存群聊列表
        def save_groups():
            path = QFileDialog.getSaveFileName(self, "保存群聊列表", "groups.txt", "文本文件(*.txt)")[0]
            if not path == "":
                contacts = self.wechat.find_all_groups()
                with open(path, 'w', encoding='utf-8') as f:
                    for contact in contacts:
                        f.write(contact + '\n')

                QMessageBox.information(self, "保存成功", "群聊列表保存成功！")

        # 读取联系人列表并加载
        def load_contacts():
            path = QFileDialog.getOpenFileName(self, "加载联系人列表", "", "文本文件(*.txt)")[0]
            if not path == "":
                with open(path, 'r', encoding='utf-8') as f:
                    for line in f.readlines():
                        self.contacts_view.addItem(f"{self.contacts_view.count()+1}:{line.strip()}")

                update_contacts()
                QMessageBox.information(self, "加载成功", "联系人列表加载成功！")

        # 增加用户列表信息
        def add_contact():
            name_list, ok = QInputDialog.getText(self, '添加用户', '输入添加的用户名(可添加多个人名，用英文逗号,分隔):')
            if ok:
                if name_list != "":
                    names = name_list.split(',')
                    for name in names:
                        id = f"{self.contacts_view.count() + 1}"
                        self.contacts_view.addItem(f"{id}:{str(name).strip()}")
                    update_contacts()

        # 删除用户信息
        def del_contact():
            # 删除选中的用户
            for i in range(self.contacts_view.count()-1, -1, -1):
                if self.contacts_view.item(i).isSelected():
                    self.contacts_view.takeItem(i)

            # 为所有剩余的用户重新编号
            for i in range(self.contacts_view.count()):
                self.contacts_view.item(i).setText(f"{i+1}:{self.contacts_view.item(i).text().split(':')[1]}")

            update_contacts()

        hbox = QHBoxLayout()

        # 左边的用户列表
        self.contacts_view = MyListWidget()

        # 加载配置文件里保存的用户
        for contact in self.config["contacts"]:
            self.contacts_view.addItem(contact)

        self.clock.contacts = self.contacts_view
        for name in self.contacts:
            self.contacts_view.addItem(name)

        hbox.addWidget(self.contacts_view)

        # 右边的按钮界面
        vbox = QVBoxLayout()
        vbox.stretch(1)

        # 用户界面的按钮
        info = QLabel("待发送用户列表")

        save_btn = QPushButton("保存微信好友列表")
        save_btn.clicked.connect(save_contacts)

        save_group_btn = QPushButton("保存微信群聊列表")
        save_group_btn.clicked.connect(save_groups)

        load_btn = QPushButton("加载用户txt文件")
        load_btn.clicked.connect(load_contacts)

        add_btn = QPushButton("添加用户")
        add_btn.clicked.connect(add_contact)

        del_btn = QPushButton("删除用户")
        del_btn.clicked.connect(del_contact)

        clear_unread_btn = QPushButton("清除未读会话")
        clear_unread_btn.clicked.connect(self._clear_unread_sessions_with_lock)

        vbox.addWidget(info)
        vbox.addWidget(save_btn)
        vbox.addWidget(save_group_btn)
        vbox.addWidget(load_btn)
        vbox.addWidget(add_btn)
        vbox.addWidget(del_btn)
        vbox.addWidget(clear_unread_btn)
        hbox.addLayout(vbox)

        return hbox

    # 定时功能界面的初始化
    def init_clock(self):
        # 在定时列表有变化后更新配置文件
        def update_schedules():
            schedules = []
            for i in range(self.time_view.count()):
                schedules.append(self.time_view.item(i).text())

            self.config["schedules"] = schedules
            self.save_config()

        # 按钮响应：增加时间
        def add_contact():
            inputs = [
                "注：在每一个时间输入框内都可以使用英文逗号“,“来一次性区分多个数值进行多次定时。\n(例：分钟框输入 10,20,30,40)",
                "月 (1~12)",
                "日 (1~31)",
                "小时（0~23）",
                "分钟 (0~59)",
                "发送信息的起点（从哪一条开始发）",
                "发送信息的终点（到哪一条结束，包括该条）",
            ]

            # 设置默认值为当前时间
            local_time = time.localtime(time.time())
            default_values = [
                str(local_time.tm_year),
                str(local_time.tm_mon),
                str(local_time.tm_mday),
                str(local_time.tm_hour),
                str(local_time.tm_min),
                "",
                "",
            ]

            dialog = MultiInputDialog(inputs, default_values)
            if dialog.exec_() == QDialog.Accepted:
                year, month, day, hour, min, st, ed = dialog.get_input()
                if year == "" or month == "" or day == "" or hour == "" or min == "" or st == "" or ed == "":
                    QMessageBox.warning(self, "输入错误", "输入不能为空！")
                    return

                else:
                    year_list = [y.strip() for y in year.split(',')]
                    month_list = [m.strip() for m in month.split(',')]
                    day_list = [d.strip() for d in day.split(',')]
                    hour_list = [h.strip() for h in hour.split(',')]
                    min_list = [m.strip() for m in min.split(',')]

                    for year, month, day, hour, min in itertools.product(year_list, month_list, day_list, hour_list, min_list):
                        input = f"{year} {month} {day} {hour} {min} {st}-{ed}"
                        self.time_view.addItem(input)

                    update_schedules()

        # 按钮响应：删除时间
        def del_contact():
            for i in range(self.time_view.count() - 1, -1, -1):
                if self.time_view.item(i).isSelected():
                    self.time_view.takeItem(i)

            update_schedules()

        # 按钮响应：开始定时
        def start_counting():
            if self.clock.time_counting is True:
                return
            else:
                self.clock.time_counting = True

            self.clock_info.setStyleSheet("color:red")
            self.clock_info.setText("定时发送（目前已开始）")
            self.clock.start()

        # 按钮响应：结束定时
        def end_counting():
            self.clock.time_counting = False
            self.clock_info.setStyleSheet("color:black")
            self.clock_info.setText("定时发送（目前未开始）")

        # 按钮相应：开启防止自动下线。开启后每隔一小时自动点击微信窗口，防止自动下线
        def prevent_offline():
            if self.clock.prevent_offline is True:
                self.clock.prevent_offline = False
                prevent_btn.setStyleSheet("color:black")
                prevent_btn.setText("防止自动下线：（目前关闭）")

            else:
                QMessageBox.information(self, "防止自动下线", "防止自动下线已开启！每隔一小时自动点击微信窗口，防"
                                                              "止自动下线。请不要在正常使用电脑时使用该策略。")

                self.clock.prevent_offline = True
                prevent_btn.setStyleSheet("color:red")
                prevent_btn.setText("防止自动下线：（目前开启）")

        hbox = QHBoxLayout()

        self.time_view = MyListWidget()
        for schedule in self.config["schedules"]:
            self.time_view.addItem(schedule)

        self.clock.clocks = self.time_view
        hbox.addWidget(self.time_view)

        vbox = QVBoxLayout()
        vbox.stretch(1)

        self.clock_info = QLabel("定时发送（目前未开始）")
        add_btn = QPushButton("添加时间")
        add_btn.clicked.connect(add_contact)
        del_btn = QPushButton("删除时间")
        del_btn.clicked.connect(del_contact)
        start_btn = QPushButton("开始定时")
        start_btn.clicked.connect(start_counting)
        end_btn = QPushButton("结束定时")
        end_btn.clicked.connect(end_counting)
        prevent_btn = QPushButton("防止自动下线：（目前关闭）")
        prevent_btn.clicked.connect(prevent_offline)

        vbox.addWidget(self.clock_info)
        vbox.addWidget(add_btn)
        vbox.addWidget(del_btn)
        vbox.addWidget(start_btn)
        vbox.addWidget(end_btn)
        vbox.addWidget(prevent_btn)
        hbox.addLayout(vbox)

        return hbox

    # 发送消息内容界面的初始化
    def init_send_msg(self):
        def update_messages():
            messages = []
            for i in range(self.msg.count()):
                messages.append(self.msg.item(i).text())

            self.config["messages"] = messages
            self.save_config()

        def append_ai_reply_to_messages():
            text = self.ai_reply_result.toPlainText().strip()
            if not text:
                QMessageBox.warning(self, "添加失败", "请先生成 AI 回复内容！")
                return

            rank = self.msg.count() + 1
            self.msg.addItem(f"{rank}:text:all::{text}")
            update_messages()
            QMessageBox.information(self, "添加成功", "AI 回复已加入待发送内容。")

        def load_text():
            path = QFileDialog.getOpenFileName(self, "加载内容文本", "", "文本文件(*.txt)")[0]
            if not path == "":
                with open(path, 'r', encoding='utf-8') as f:
                    for line in f.readlines():
                        self.msg.addItem(f"{self.msg.count()+1}:text:{line.strip()}")

                QMessageBox.information(self, "加载成功", "内容文本加载成功！")

        def add_text():
            inputs = [
                "是否需要at他人(无则不填，有则填写所有你要at的人名，用英文逗号分隔。要at所有人就填写'所有人')",
                "请输入发送的文本内容(如果需要换行则输入\\n，例如你好\\n吃饭了吗？)",
                "请指定发送给哪些用户(1,2,3代表发送给前三位用户)，如需全部发送请忽略此项",
            ]
            dialog = MultiInputDialog(inputs)
            if dialog.exec_() == QDialog.Accepted:
                at, text, to = dialog.get_input()
                to = "all" if to == "" else to
                if text != "":
                    rank = self.msg.count() + 1
                    self.msg.addItem(f"{rank}:text:{to}:{at}:{str(text)}")
                    update_messages()

        def add_file():
            dialog = FileDialog()
            if dialog.exec_() == QDialog.Accepted:
                to, paths = dialog.get_input()
                to = "all" if to == "" else to
                if paths != "":
                    path_list = paths.split(";")
                    for path in path_list:
                        path = path.strip()
                        if path != "":
                            self.msg.addItem(f"{self.msg.count()+1}:file:{to}:{str(path)}")
                    update_messages()

        def del_content():
            for i in range(self.msg.count() - 1, -1, -1):
                if self.msg.item(i).isSelected():
                    self.msg.takeItem(i)

            for i in range(self.msg.count()):
                self.msg.item(i).setText(f"{i+1}:"+self.msg.item(i).text().split(':', 1)[1])

            update_messages()

        def try_load_current_context():
            current_name_getter = getattr(self.wechat, "get_current_name", None)
            if not callable(current_name_getter):
                QMessageBox.warning(self, "读取失败", "当前版本对象不支持获取当前聊天窗口名称。")
                return

            try:
                name = current_name_getter()
            except Exception as e:
                QMessageBox.warning(self, "读取失败", f"无法获取当前聊天窗口信息：{e}")
                return

            dialogs_getter = getattr(self.wechat, "get_dialogs", None)
            if not callable(dialogs_getter):
                QMessageBox.warning(self, "读取失败", "当前版本对象不支持读取聊天内容，请手动粘贴上下文。")
                return

            try:
                dialogs = dialogs_getter(name, AI_CONTEXT_DIALOG_COUNT, search_user=False)
            except NotImplementedError:
                QMessageBox.information(self, "暂未支持", "当前微信版本暂不支持自动提取聊天上下文，请手动粘贴上下文后再生成 AI 回复。")
                return
            except Exception as e:
                QMessageBox.warning(self, "读取失败", f"读取当前聊天上下文失败：{e}")
                return

            if not dialogs:
                QMessageBox.information(self, "没有内容", "当前聊天窗口没有读取到可用上下文。")
                return

            self.ai_context_input.setPlainText(self._format_dialogs_for_context(dialogs))
            QMessageBox.information(self, "读取成功", "已尝试从当前聊天窗口填充上下文。")

        def generate_ai_reply_text():
            context = self.ai_context_input.toPlainText().strip()
            settings = self.get_ai_settings()
            try:
                reply = generate_reply(
                    api_base=settings["ai_api_base"],
                    api_key=settings["ai_api_key"],
                    model=settings["ai_model"],
                    context=context,
                    system_prompt=settings["ai_system_prompt"],
                )
            except AIReplyError as e:
                QMessageBox.warning(self, "AI 生成失败", str(e))
                return
            except Exception as e:
                QMessageBox.warning(self, "AI 生成失败", f"生成回复时出现未知错误：{e}")
                return

            self.ai_reply_result.setPlainText(reply)
            if self.ai_auto_add_checkbox.isChecked():
                append_ai_reply_to_messages()

        def send_msg(gap=None, st=None, ed=None):
            self.hotkey_pressed = False
            interval = send_interval.spin_box.value()

            try:
                with self.wechat_lock:
                    if st is None:
                        st = 1
                        ed = self.msg.count()

                    for user_i in range(self.contacts_view.count()):
                        time.sleep(int(interval))

                        rank, name = self.contacts_view.item(user_i).text().split(':', 1)
                        search_user = True

                        for msg_i in range(st - 1, ed):
                            if self.hotkey_pressed is True:
                                QMessageBox.warning(self, "发送失败", f"热键已按下，已停止发送！")
                                return

                            msg = self.msg.item(msg_i).text().replace("\\n", "\n")
                            _, type, to, content = msg.split(':', 3)
                            if to == "all" or str(rank) in to.split(','):
                                if type == "text":
                                    at_names, text = content.split(":", 1)
                                    at_names = at_names.split(",")
                                    result = self.wechat.send_msg(name, at_names, text, search_user)
                                    if not result and search_user:
                                        print(f"跳过无效联系人: {name}")
                                        break
                                elif type == "file":
                                    self.wechat.send_file(name, content, search_user)

                                search_user = False

            except Exception as e:
                QMessageBox.warning(self, "发送失败", f"发送失败！请检查内容格式或是否有遗漏步骤！\n错误信息：{e}")
                return

        vbox_left = QVBoxLayout()
        info = QLabel("添加要发送的内容（程序将按顺序发送）")

        self.msg = MyListWidget()
        for message in self.config["messages"]:
            self.msg.addItem(message)

        self.clock.send_func = send_msg
        self.clock.prevent_func = self._prevent_offline_with_lock

        send_btn = QPushButton("发送")
        send_btn.clicked.connect(send_msg)

        send_interval = MySpinBox("发送不同用户时的间隔（秒）")
        send_interval.spin_box.setValue(self.config["settings"]["send_interval"])

        def change_spin_box():
            interval = send_interval.spin_box.value()
            self.config["settings"]["send_interval"] = interval
            self.save_config()

        send_interval.spin_box.valueChanged.connect(change_spin_box)

        search_wait = MyDoubleSpinBox("搜索联系人等待时间（秒）")
        search_wait.spin_box.setValue(self.config["settings"].get("search_wait", 0.3))

        def change_search_wait():
            val = search_wait.spin_box.value()
            self.config["settings"]["search_wait"] = val
            self.wechat.search_wait = val
            self.save_config()

        search_wait.spin_box.valueChanged.connect(change_search_wait)

        ai_group = QGroupBox("AI 自动回复")
        ai_layout = QVBoxLayout()
        ai_layout.addWidget(QLabel("聊天上下文"))
        self.ai_context_input = QTextEdit()
        self.ai_context_input.setPlaceholderText("可手动粘贴聊天上下文；也可点击“尝试读取当前聊天上下文”。")
        self.ai_context_input.setMinimumHeight(120)
        ai_layout.addWidget(self.ai_context_input)

        ai_context_btn_layout = QHBoxLayout()
        load_context_btn = QPushButton("尝试读取当前聊天上下文")
        load_context_btn.clicked.connect(try_load_current_context)
        ai_settings_btn = QPushButton("AI 设置")
        ai_settings_btn.clicked.connect(self.open_ai_settings_dialog)
        ai_context_btn_layout.addWidget(load_context_btn)
        ai_context_btn_layout.addWidget(ai_settings_btn)
        ai_layout.addLayout(ai_context_btn_layout)

        ai_layout.addWidget(QLabel("AI 生成回复"))
        self.ai_reply_result = QTextEdit()
        self.ai_reply_result.setPlaceholderText("点击“AI生成回复”后，结果会显示在这里。")
        self.ai_reply_result.setMinimumHeight(120)
        ai_layout.addWidget(self.ai_reply_result)

        self.ai_auto_add_checkbox = QCheckBox("生成后自动加入待发送内容")
        self.ai_auto_add_checkbox.setChecked(self.config["settings"].get("ai_auto_add_to_messages", False))

        def change_ai_auto_add(state):
            self.config["settings"]["ai_auto_add_to_messages"] = bool(state)
            self.save_config()

        self.ai_auto_add_checkbox.stateChanged.connect(change_ai_auto_add)
        ai_layout.addWidget(self.ai_auto_add_checkbox)

        ai_action_layout = QHBoxLayout()
        generate_ai_btn = QPushButton("AI生成回复")
        generate_ai_btn.clicked.connect(generate_ai_reply_text)
        append_ai_btn = QPushButton("添加到待发送内容")
        append_ai_btn.clicked.connect(append_ai_reply_to_messages)
        ai_action_layout.addWidget(generate_ai_btn)
        ai_action_layout.addWidget(append_ai_btn)
        ai_layout.addLayout(ai_action_layout)

        ai_group.setLayout(ai_layout)

        content_action_layout = QHBoxLayout()

        text_btn = QPushButton("添加文本内容")
        text_btn.clicked.connect(add_text)

        file_btn = QPushButton("添加文件")
        file_btn.clicked.connect(add_file)

        del_btn = QPushButton("删除选中内容")
        del_btn.clicked.connect(del_content)

        load_btn = QPushButton("加载内容txt文件")
        load_btn.clicked.connect(load_text)

        content_action_layout.addWidget(text_btn)
        content_action_layout.addWidget(file_btn)
        content_action_layout.addWidget(del_btn)
        content_action_layout.addWidget(load_btn)

        vbox_left.addWidget(info)
        vbox_left.addLayout(content_action_layout)
        vbox_left.addWidget(self.msg)
        vbox_left.addWidget(send_interval)
        vbox_left.addWidget(search_wait)
        vbox_left.addWidget(send_btn)
        vbox_left.addWidget(ai_group)

        hbox = QHBoxLayout()
        hbox.addLayout(vbox_left)

        return hbox

    def init_version_choose(self):
        def switch_version(label):
            self.config["settings"]["system_version"] = label
            self._reinit_wechat()
            self.save_config()

        info = QLabel("请选择你的微信版本（如果没有严格匹配，则选择你当前版本附近的版本号）")
        combo = QComboBox()
        combo.addItems(get_version_labels())

        saved = self.config["settings"].get("system_version", get_default_version())
        if saved in VERSIONS:
            combo.setCurrentText(saved)

        combo.currentTextChanged.connect(switch_version)

        vbox = QVBoxLayout()
        vbox.addWidget(info)
        vbox.addWidget(combo)
        return vbox

    def init_language_choose(self):
        def switch_language():
            if lang_zh_CN_btn.isChecked():
                self.wechat.lc = WeChatLocale("zh-CN")
                self.config["settings"]["language"] = "zh-CN"
            elif lang_zh_TW_btn.isChecked():
                self.wechat.lc = WeChatLocale("zh-TW")
                self.config["settings"]["language"] = "zh-TW"
            elif lang_en_btn.isChecked():
                self.wechat.lc = WeChatLocale("en-US")
                self.config["settings"]["language"] = "en-US"
            self.save_config()

        info = QLabel("请选择你的微信系统语言")
        lang_zh_CN_btn = QRadioButton("简体中文")
        lang_zh_TW_btn = QRadioButton("繁体中文")
        lang_en_btn = QRadioButton("English")

        if self.config["settings"]["language"] == "zh-CN":
            lang_zh_CN_btn.setChecked(True)
        elif self.config["settings"]["language"] == "zh-TW":
            lang_zh_TW_btn.setChecked(True)
        elif self.config["settings"]["language"] == "en-US":
            lang_en_btn.setChecked(True)

        lang_zh_CN_btn.clicked.connect(switch_language)
        lang_zh_TW_btn.clicked.connect(switch_language)
        lang_en_btn.clicked.connect(switch_language)

        hbox = QHBoxLayout()
        hbox.addWidget(lang_zh_CN_btn)
        hbox.addWidget(lang_zh_TW_btn)
        hbox.addWidget(lang_en_btn)

        vbox = QVBoxLayout()
        vbox.addWidget(info)
        vbox.addLayout(hbox)
        return vbox

    def closeEvent(self, event):
        self.clock.time_counting = False
        super().closeEvent(event)

    def initUI(self):
        main_layout = QVBoxLayout(self)
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.NoFrame)

        content_widget = QWidget()
        vbox = QVBoxLayout(content_widget)

        hotkey_widget = QWidget()
        hotkey_layout = QHBoxLayout()
        hotkey_info_label = QLabel(f"当前微信启动快捷键: {self.config['settings'].get('wechat_hotkey', '{Ctrl}{Alt}w')}")
        self.hotkey_info_label = hotkey_info_label

        change_hotkey_btn = QPushButton("更改快捷键（内含必看说明！）")
        ai_setting_btn = QPushButton("AI 回复设置")
        ai_setting_btn.clicked.connect(self.open_ai_settings_dialog)

        def open_hotkey_dialog():
            dialog = QDialog(self)
            dialog.setWindowTitle("修改微信启动快捷键")
            dialog.setMinimumWidth(500)

            layout = QVBoxLayout()
            notice_label = QLabel(
                "⚠️ 重要说明：\n\n"
                "程序使用微信内置的快捷键来打开/隐藏微信窗口。\n"
                "请确保下方设置的快捷键与微信中的设置一致。\n\n"
                "微信快捷键查看方式：\n"
                "微信 → 设置 → 快捷键 → 显示/隐藏窗口\n\n"
                "⚠️ 注意事项：\n"
                "• 如果微信已经打开且在前台，再次按快捷键会导致微信窗口被隐藏\n"
                "• 为避免此问题，建议在使用定时发送功能前，先手动关闭或最小化微信窗口\n"
                "• 这样可以确保程序能够正常打开微信并发送消息"
            )
            notice_label.setWordWrap(True)
            layout.addWidget(notice_label)

            input_layout = QHBoxLayout()
            input_label = QLabel("快捷键:")
            input_edit = QLineEdit()
            current_hotkey = self.config["settings"].get("wechat_hotkey", "{Ctrl}{Alt}w")
            input_edit.setText(current_hotkey)
            input_edit.setPlaceholderText("例如: {Ctrl}{Alt}w")
            input_layout.addWidget(input_label)
            input_layout.addWidget(input_edit)
            layout.addLayout(input_layout)

            button_layout = QHBoxLayout()
            ok_btn = QPushButton("确定")
            cancel_btn = QPushButton("取消")

            def on_ok():
                new_hotkey = input_edit.text().strip()
                if new_hotkey:
                    self.config["settings"]["wechat_hotkey"] = new_hotkey
                    self.wechat.hotkey = new_hotkey
                    self.save_config()
                    self.hotkey_info_label.setText(f"当前微信启动快捷键: {new_hotkey}")
                dialog.accept()

            ok_btn.clicked.connect(on_ok)
            cancel_btn.clicked.connect(dialog.reject)
            button_layout.addStretch()
            button_layout.addWidget(ok_btn)
            button_layout.addWidget(cancel_btn)
            layout.addLayout(button_layout)

            dialog.setLayout(layout)
            dialog.exec_()

        change_hotkey_btn.clicked.connect(open_hotkey_dialog)

        hotkey_layout.addWidget(hotkey_info_label)
        hotkey_layout.addWidget(change_hotkey_btn)
        hotkey_layout.addWidget(ai_setting_btn)
        hotkey_layout.addStretch()
        hotkey_widget.setLayout(hotkey_layout)

        version = self.init_version_choose()
        lang = self.init_language_choose()
        contacts = self.init_choose_contacts()
        msg_widget = self.init_send_msg()
        clock = self.init_clock()

        vbox.addWidget(hotkey_widget)
        vbox.addLayout(version)
        vbox.addLayout(lang)
        vbox.addLayout(contacts)
        vbox.addStretch(5)
        vbox.addLayout(msg_widget)
        vbox.addStretch(5)
        vbox.addLayout(clock)
        vbox.addStretch(1)

        scroll_area.setWidget(content_widget)
        main_layout.addWidget(scroll_area)
        self.setWindowTitle('EasyChat微信助手')
        screen = QApplication.primaryScreen()
        if screen is not None:
            available_rect = screen.availableGeometry()
            width = min(1200, max(900, int(available_rect.width() * 0.75)))
            height = min(900, max(700, int(available_rect.height() * 0.85)))
            self.resize(min(width, available_rect.width()), min(height, available_rect.height()))
        self.show()


if __name__ == '__main__':
    app = QApplication(sys.argv)
    ex = WechatGUI()
    sys.exit(app.exec_())
