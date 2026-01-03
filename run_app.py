import streamlit.web.cli as stcli
import os
import sys
import threading
import time
import webbrowser
import socket
from pathlib import Path
import traceback
import urllib.request
import urllib.error
import subprocess
import signal

def resolve_path(path):
    """
    取得資源的絕對路徑。
    在開發環境下使用 os.path.abspath
    在 PyInstaller 打包後使用 sys._MEIPASS
    """
    if hasattr(sys, '_MEIPASS'):
        return os.path.join(sys._MEIPASS, path)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), path)

def find_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]

def is_port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False

def is_streamlit_healthy(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=0.5) as resp:
            if resp.status != 200:
                return False
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=0.8) as resp:
            return 200 <= resp.status < 400
    except (urllib.error.URLError, OSError):
        return False

if __name__ == '__main__':
    log_path = Path.home() / "Library" / "Logs" / "JiraHelper.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_file = log_path.open("a", encoding="utf-8")
        sys.stdout = log_file
        sys.stderr = log_file
        print("\n=== JiraHelper start ===", flush=True)
    except Exception:
        log_file = None

    def terminate_existing_instances():
        if sys.platform != "darwin":
            return
        try:
            output = subprocess.check_output(["ps", "-ax", "-o", "pid=,comm="], text=True)
            current_pid = os.getpid()
            candidate_pids = []
            for line in output.splitlines():
                parts = line.strip().split(None, 1)
                if len(parts) != 2:
                    continue
                pid_str, cmd = parts
                try:
                    pid = int(pid_str)
                except ValueError:
                    continue
                if pid == current_pid:
                    continue
                if "JiraHelper.app/Contents/MacOS/JiraHelper" in cmd:
                    candidate_pids.append(pid)
            for pid in candidate_pids:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    continue
            if candidate_pids:
                time.sleep(0.8)
            for pid in candidate_pids:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    continue
            if candidate_pids:
                print(f"Terminated existing instances: {candidate_pids}", flush=True)
        except Exception:
            print("Failed to terminate existing instances", flush=True)

    terminate_existing_instances()

    # 1. 定義 app.py 的路徑
    # 注意：在 build.yml 中，我們會把 app.py 放入打包檔的根目錄
    app_path = resolve_path("app.py")

    # 2. 模擬命令列參數: streamlit run app.py --global.developmentMode=false
    server_port = find_free_port()
    sys.argv = [
        "streamlit",
        "run",
        app_path,
        "--global.developmentMode=false",
        "--server.headless=true",  # 不顯示伺服器啟動訊息
        "--server.address=127.0.0.1",
        f"--server.port={server_port}",
    ]

    # 3. 啟動後自動開啟本機網址（避免需要手動輸入）
    def open_browser_when_ready(port, timeout_s=30):
        start = time.time()
        while time.time() - start < timeout_s:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    print(f"Server ready on port {port}", flush=True)
                    webbrowser.open(f"http://localhost:{port}")
                    return
            except OSError:
                time.sleep(0.5)

    threading.Thread(target=open_browser_when_ready, args=(server_port,), daemon=True).start()

    # 4. 啟動 Streamlit
    try:
        sys.exit(stcli.main())
    except Exception:
        print("Unhandled exception in Streamlit runner:", flush=True)
        print(traceback.format_exc(), flush=True)
        raise
