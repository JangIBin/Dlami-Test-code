import os, sys, subprocess, pathlib

def main():
    cfg = os.getenv("DLAMI_TEST_CONFIG", "config.yml")
    if not pathlib.Path(cfg).exists():
        print(f"[WARN] {cfg} ファイルが存在しません。 config.example.ymlをコピーして設定します。）
    cmd = [sys.executable, "-m", "pytest", "-q"]
    raise SystemExit(subprocess.call(cmd))

if __name__ == "__main__":
    main()
