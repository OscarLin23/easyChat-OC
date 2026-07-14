import importlib
import platform
import sys

MODULES = [
    "PyQt5",
    "keyboard",
    "pandas",
    "pyautogui",
    "pyperclip",
    "uiautomation",
    "win32clipboard",
]


def main():
    print(f"Python: {sys.version}")
    print(f"Platform: {platform.platform()}")
    print(f"Architecture: {platform.architecture()[0]}")
    print()

    failed = []
    for module_name in MODULES:
        try:
            importlib.import_module(module_name)
            print(f"[OK] {module_name}")
        except Exception as e:
            failed.append((module_name, e))
            print(f"[FAIL] {module_name}: {e}")

    print()
    if failed:
        print("环境检查未通过，请先安装或修复以上依赖。")
        raise SystemExit(1)

    print("环境检查通过。")


if __name__ == '__main__':
    main()
