#!/bin/bash
echo "========================================================"
echo "     正在重置 Python 環境 (Factory Reset)..."
echo "========================================================"

# 1. 清理舊環境與暫存檔
echo "[1/4] 正在刪除舊的虛擬環境與暫存檔..."
rm -rf venv .venv build dist *.spec

# 2. 建立新的虛擬環境
echo "[2/4] 正在建立全新的虛擬環境 (.venv)..."
python3 -m venv .venv

# 3. 啟用環境並升級 pip
echo "[3/4] 啟用環境並更新 pip..."
source .venv/bin/activate
pip install --upgrade pip --trusted-host pypi.org --trusted-host pypi.python.org --trusted-host files.pythonhosted.org

# 4. 安裝套件
echo "[4/4] 重新安裝套件 (加入信任憑證參數)..."
pip install -r requirements.txt --trusted-host pypi.org --trusted-host pypi.python.org --trusted-host files.pythonhosted.org

echo "========================================================"
echo "✅ 環境重置完成！"
echo "請在 VS Code 中按下 Cmd+Shift+P -> Python: Select Interpreter -> 選擇 .venv"
echo "========================================================"
