from pathlib import Path
import subprocess


# 用来自动打包成exe程序
def main():
    root = Path(__file__).resolve().parent
    entry = root / "wechat_gui.py"
    dist = root / "dist"
    cmd = [
        "pyinstaller.exe",
        "-Fw",
        "--noupx",
        "--collect-submodules",
        "versions",
        str(entry),
        "--distpath",
        str(dist),
    ]

    # 执行命令并打印输出
    subprocess.run(cmd, check=True)


if __name__ == '__main__':
    main()
