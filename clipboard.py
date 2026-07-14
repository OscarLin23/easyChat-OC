import win32clipboard
from ctypes import *


class DROPFILES(Structure):
	_fields_ = [
		("pFiles", c_uint),
		("x", c_long),
		("y", c_long),
		("fNC", c_int),
		("fWide", c_bool),
	]


# DROPFILES 头 + UTF-16 文件路径列表，用于模拟资源管理器复制文件到剪贴板
metadata = bytes(DROPFILES(sizeof(DROPFILES), 0, 0, 0, True))


def setClipboardFiles(paths):
	files = ("\0".join(paths)).replace("/", "\\")
	data = files.encode("U16")[2:] + b"\0\0"
	win32clipboard.OpenClipboard()
	try:
		win32clipboard.EmptyClipboard()
		win32clipboard.SetClipboardData(
			win32clipboard.CF_HDROP, metadata + data)
	finally:
		win32clipboard.CloseClipboard()


def readClipboardFilePaths():
	win32clipboard.OpenClipboard()
	try:
		return win32clipboard.GetClipboardData(win32clipboard.CF_HDROP)
	finally:
		win32clipboard.CloseClipboard()
