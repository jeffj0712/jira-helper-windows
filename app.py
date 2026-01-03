import streamlit as st
import pandas as pd
from st_aggrid import AgGrid, GridOptionsBuilder, GridUpdateMode, DataReturnMode, JsCode
import requests
import json
import base64
import time
from pathlib import Path
import os
import sys

# 設定頁面配置
st.set_page_config(page_title="Magnolia Jira Helper", layout="wide")

# 初始化執行狀態與任務資料
if 'run_state' not in st.session_state: st.session_state.run_state = 'IDLE'
if 'current_idx' not in st.session_state: st.session_state.current_idx = 0
if 'results' not in st.session_state: st.session_state.results = []
if 'exec_mode' not in st.session_state: st.session_state.exec_mode = None
if 'exec_targets' not in st.session_state: st.session_state.exec_targets = []
if 'exec_source_df' not in st.session_state: st.session_state.exec_source_df = None
if 'step3_dry_run' not in st.session_state: st.session_state['step3_dry_run'] = False
if 'step3_running' not in st.session_state: st.session_state['step3_running'] = False
if 'step3_paused' not in st.session_state: st.session_state['step3_paused'] = False
if 'step3_stop_requested' not in st.session_state: st.session_state['step3_stop_requested'] = False

def clean_id(val):
    """將 IssueIndex 等 ID 轉為乾淨的字串，移除 .0 尾碼並處理 NaN"""
    if pd.isna(val): return ""
    s = str(val).strip()
    if s.endswith('.0'):
        s = s[:-2]
    return s

@st.cache_data
def load_excel_data(file):
    """快取讀取邏輯，並加入唯一識別碼以利後續合併"""
    df = pd.read_excel(file)
    df['_row_id'] = range(len(df)) # 建立內部 ID 用於精準合併編輯後的資料
    return df

def generate_payload(group_df, project_key, mode="CREATE"):
    """
    根據 VBA 邏輯，將同一組 IssueIndex 的資料轉換為 Jira Payload
    """
    # 取第一筆資料作為主檔資料 (Header)
    head = group_df.iloc[0]
    
    # 安全取得欄位值的輔助函式
    def get_val(col, default=""):
        if col in head and pd.notna(head[col]):
            return str(head[col]).strip()
        return default

    # 1. 建構測試步驟 (Steps) - 對應 VBA 的 customfield_13402
    steps_rows = []
    for _, row in group_df.iterrows():
        action = str(row.get('Action', '')) if pd.notna(row.get('Action')) else ""
        input_val = str(row.get('Input', '')) if pd.notna(row.get('Input')) else ""
        expect = str(row.get('Expected result', '')) if pd.notna(row.get('Expected result')) else ""
        
        # 只有當步驟有內容時才加入
        if action or input_val or expect:
            steps_rows.append({
                "isGroup": False,
                "cells": [action, input_val, expect]
            })

    # 2. 建構主 Payload
    fields = {
        "summary": get_val('summary', 'No Summary'),
        "description": get_val('Description', ''),
        "priority": {"name": get_val('Priority', 'Medium')},
        # 若 Excel 有 assigneeId 且不為空，才加入此欄位
        **({"assignee": {"name": get_val('assigneeId')}} if get_val('assigneeId') else {}),
        # TestFlo Steps
        "customfield_13402": {"stepsRows": steps_rows},
    }

    # --- 自定義欄位對應 (依照 VBA) ---
    tctf_type = get_val('TCTF-Type')
    if tctf_type:
        fields["customfield_13478"] = {"value": tctf_type.upper()}
    pos_neg = get_val('正/負向')
    if pos_neg:
        fields["customfield_13467"] = {"value": pos_neg}
    boundary_case = get_val('邊界值案例')
    if boundary_case:
        fields["customfield_13468"] = {"value": boundary_case}
    system_val = get_val('系統')
    if system_val:
        fields["customfield_13905"] = [system_val]
    repo_path = get_val('Test Repository path')
    if repo_path and mode == "CREATE":
        fields["customfield_13416"] = [repo_path]

    if mode == "CREATE":
        fields["project"] = {"key": project_key}
        fields["issuetype"] = {"name": "Test Case Template"}

    payload = {"fields": fields}
    
    return payload

def send_to_jira(issue_key, payload, jira_url, auth, verify_ssl=True, dry_run=False, mode="CREATE"):
    """
    執行 API 呼叫
    """
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Basic {auth}"
    }

    is_update = (mode == "UPDATE")
    issue_key_str = str(issue_key).strip() if issue_key and str(issue_key).strip() != 'nan' else None
    
    if is_update and not issue_key_str:
        return False, "Missing Jira Issue Key for update", "PUT"

    if is_update:
        method = "PUT"
        url = f"{jira_url.rstrip('/')}/rest/api/2/issue/{issue_key_str}"
    else:
        method = "POST"
        url = f"{jira_url.rstrip('/')}/rest/api/2/issue"

    if dry_run:
        time.sleep(0.1)
        msg = f"[模擬] {method} 成功"
        if is_update:
            msg += f" (Target: {issue_key_str})"
        return True, msg, method

    try:
        if is_update:
            response = requests.put(url, headers=headers, data=json.dumps(payload), timeout=15, verify=verify_ssl)
        else:
            response = requests.post(url, headers=headers, data=json.dumps(payload), timeout=15, verify=verify_ssl)
            
        if response.status_code in [200, 201, 204]:
            ret_key = response.json().get('key') if method == "POST" else issue_key_str
            return True, ret_key, method
        else:
            return False, f"Error {response.status_code}: {response.text}", method
    except Exception as e:
        return False, str(e), method

def check_selection_mark(val):
    """檢查 Excel 儲存格是否有標記 'v' (不分大小寫)"""
    return pd.notna(val) and str(val).strip().lower() == 'v'

def main():
    def resolve_resource_path(path):
        if hasattr(sys, '_MEIPASS'):
            return os.path.join(sys._MEIPASS, path)
        return os.path.join(os.path.abspath("."), path)
    # --- 1. 側邊欄設定 ---
    with st.sidebar:
        st.header("Jira 連線設定")
        jira_url = st.text_input("Jira domain", value="https://your-domain.atlassian.net")
        username = st.text_input("Jira 帳號")
        api_token = st.text_input("Jira 密碼", type="password")
        project_key = st.text_input("Project Key", value="F0") # 預設 F0
        
        st.markdown("---")
        verify_ssl = False

    st.title("Magnolia Jira Helper")

    # --- 2. 檔案上傳 ---
    with st.container(border=True):
        st.markdown("#### 📂 步驟 1: 上傳測試案例")
        st.info("說明：請上傳測試案例 Excel ，透過在 `create` 或 `update` 欄位填寫 'v' 來選取本次要執行的案例，範例 excel 可參考資料夾內的 test case example.xlsx")
        uploaded_file = st.file_uploader("請上傳 Excel 檔案 (.xlsx)", type=['xlsx'])

    if uploaded_file:
        try:
            # 讀取檔案 (僅在初次上傳時執行)
            uploaded_file_id = (
                uploaded_file.name,
                getattr(uploaded_file, "size", None),
                getattr(uploaded_file, "type", None),
            )
            if st.session_state.get('uploaded_file_id') != uploaded_file_id:
                st.session_state['uploaded_file_id'] = uploaded_file_id
                st.session_state.pop('full_df', None)
                st.session_state.pop('preview_CREATE_unique_indices', None)
                st.session_state.pop('preview_CREATE_current_df', None)
                st.session_state.pop('preview_CREATE_can_proceed', None)
                st.session_state.pop('preview_CREATE_has_warnings', None)
                st.session_state.pop('preview_CREATE_warnings_confirmed', None)
                st.session_state.pop('preview_UPDATE_unique_indices', None)
                st.session_state.pop('preview_UPDATE_current_df', None)
                st.session_state.pop('preview_UPDATE_can_proceed', None)
                st.session_state.pop('preview_UPDATE_has_warnings', None)
                st.session_state.pop('preview_UPDATE_warnings_confirmed', None)
                st.session_state['step3_running'] = False
                st.session_state['step3_paused'] = False
                st.session_state['step3_stop_requested'] = False

            if 'full_df' not in st.session_state:
                raw_df = load_excel_data(uploaded_file)
                
                # --- 資料前處理：處理 create 與 update 的標記擴散 ---
                # 檢查欄位是否存在
                if 'create' not in raw_df.columns: raw_df['create'] = None
                if 'update' not in raw_df.columns: raw_df['update'] = None

                # 邏輯：根據 IssueIndex 分組，若該組任一列有 'v'，則全組標記為 True
                # 這樣使用者只需在 Header 列打勾，程式自動抓取所有步驟
                raw_df['IssueIndex_Clean'] = raw_df['IssueIndex'].apply(clean_id)
                
                # 找出被標記的 Index
                create_indices = set(raw_df[raw_df['create'].apply(check_selection_mark)]['IssueIndex_Clean'])
                update_indices = set(raw_df[raw_df['update'].apply(check_selection_mark)]['IssueIndex_Clean'])
                
                # 標記擴散
                raw_df['__is_create'] = raw_df['IssueIndex_Clean'].isin(create_indices)
                raw_df['__is_update'] = raw_df['IssueIndex_Clean'].isin(update_indices)
                
                st.session_state.full_df = raw_df

            full_df = st.session_state.full_df
            
            # 檢查必要欄位
            required_cols = ['IssueIndex', 'summary', 'Action', 'Input', 'Expected result']
            missing_cols = [col for col in required_cols if col not in full_df.columns]
            
            if missing_cols:
                st.error(f"❌ Excel 缺少必要欄位: {', '.join(missing_cols)}")
                st.stop()

            # --- 3. 資料檢視與預檢 (Tabs) ---
            with st.container(border=True):
                st.markdown("#### 🔍 步驟 2: 資料檢視與預檢")
                st.info("說明：請在下方分頁中檢視並確認欲新增或更新的測試案例，系統將進行預檢以確保資料完整性。若有警告訊息，請確認無誤後再進行批次執行。")
                tab_create, tab_update = st.tabs(["新增測試案例", "更新現有案例"])
                
                def render_review_tab(mode_key):
                    # 根據模式篩選資料
                    if mode_key == "CREATE":
                        target_df = full_df[full_df['__is_create']].copy()
                        empty_msg = "Excel 中沒有標記為 `create = v` 的案例。"
                    else:
                        target_df = full_df[full_df['__is_update']].copy()
                        empty_msg = "Excel 中沒有標記為 `update = v` 的案例。"

                    if target_df.empty:
                        st.info(empty_msg)
                        # 清除先前的預檢快取，避免顯示過期的步驟3
                        st.session_state[f"preview_{mode_key}_unique_indices"] = []
                        st.session_state[f"preview_{mode_key}_current_df"] = pd.DataFrame()
                        st.session_state[f"preview_{mode_key}_can_proceed"] = False
                        st.session_state[f"preview_{mode_key}_has_warnings"] = False
                        st.session_state[f"preview_{mode_key}_warnings_confirmed"] = False
                        return

                    # 顯示資料預覽 (AgGrid) - 唯讀或可編輯視需求而定，這裡設為可編輯以便修正
                    gb = GridOptionsBuilder.from_dataframe(target_df)
                    gb.configure_column("IssueIndex", rowGroup=True, hide=True)
                    gb.configure_column("_row_id", hide=True)
                    gb.configure_column("__is_create", hide=True)
                    gb.configure_column("__is_update", hide=True)
                    gb.configure_default_column(editable=True, groupable=True, filter=True, sortable=True, resizable=True, minWidth=120)
                    grid_options = gb.build()
                    
                    st.markdown(f"**待處理清單 ({len(target_df)} 列)**")
                    grid_response = AgGrid(
                        target_df,
                        gridOptions=grid_options,
                        height=300,
                        theme='alpine',
                        key=f"grid_{mode_key}"
                    )
                    
                    # 取得最新資料 (含編輯後)
                    current_df = grid_response['data'] if grid_response['data'] is not None else target_df
                    if 'IssueIndex' in current_df.columns:
                        current_df['IssueIndex_Clean'] = current_df['IssueIndex'].apply(clean_id)
                    
                    # --- 預檢核邏輯 ---
                    unique_indices = current_df['IssueIndex_Clean'].unique()
                    st.markdown(f"共計 **{len(unique_indices)}** 個案例。")
                    
                    can_proceed = True
                    errors = []
                    warnings = []
                    
                    for idx in unique_indices:
                        group_df = current_df[current_df['IssueIndex_Clean'] == idx]
                        if group_df.empty: continue
                        
                        sample = group_df.iloc[0]
                        key_val = sample.get('Jira Issue Key')
                        has_key = pd.notna(key_val) and str(key_val).strip() != "" and str(key_val).strip().lower() != "nan"
                        key = str(key_val).strip() if has_key else ""
                        
                        if mode_key == "CREATE" and has_key:
                            warnings.append(f"案例 {idx}: 已有 Jira Key ({key})，新增模式將建立重複案例。")
                        elif mode_key == "UPDATE" and not has_key:
                            errors.append(f"案例 {idx}: 缺少 Jira Issue Key，無法進行更新。")

                    if errors or warnings:
                        with st.container(height=150):
                            for err in errors: st.error(err)
                            for wrn in warnings: st.warning(wrn)
                    
                    if errors:
                        can_proceed = False
                        st.error("❌ 預檢失敗：請修正上述錯誤後再繼續。")
                        st.session_state[f"preview_{mode_key}_has_warnings"] = False
                        st.session_state[f"preview_{mode_key}_warnings_confirmed"] = False
                    elif warnings:
                        # 當有 warnings 時自動視為已確認（移除手動確認按鈕）
                        can_proceed = True
                        st.session_state[f"preview_{mode_key}_has_warnings"] = True
                        st.session_state[f"preview_{mode_key}_warnings_confirmed"] = True
                    else:
                        st.success("✅ 預檢通過")
                        st.session_state[f"preview_{mode_key}_has_warnings"] = False
                        st.session_state[f"preview_{mode_key}_warnings_confirmed"] = False

                    # 儲存預檢結果，供外部步驟 3 使用（將執行區塊移至步驟 2 之外）
                    st.session_state[f"preview_{mode_key}_unique_indices"] = list(unique_indices)
                    st.session_state[f"preview_{mode_key}_current_df"] = current_df
                    st.session_state[f"preview_{mode_key}_can_proceed"] = can_proceed

                def run_batch_process(mode_key, target_indices, source_df, dry_run_override=None, show_payload_override=None):
                    if not (jira_url and username and api_token and project_key):
                        st.error("請於側邊欄完成 Jira 環境設定！")
                        st.session_state['step3_running'] = False
                        st.session_state['step3_paused'] = False
                        st.session_state['step3_stop_requested'] = False
                        return

                    auth_str = f"{username}:{api_token}"
                    auth_b64 = base64.b64encode(auth_str.encode()).decode()

                    # 建立 Log 視窗與進度條
                    progress_bar = st.progress(0)
                    status_text = st.empty()
                    results = []
                    
                    # 使用 container 顯示捲動日誌
                    log_container = st.container(height=300)
                    
                    for i, idx in enumerate(target_indices):
                        # 檢查是否使用者要求停止
                        if st.session_state.get('step3_stop_requested', False):
                            with log_container:
                                st.warning(f"已收到停止請求，終止剩餘 {len(target_indices) - i} 個案例。")
                            break
                        # 支援暫停機制（簡單輪詢）
                        while st.session_state.get('step3_paused', False):
                            status_text.text(f"已暫停 (處理到 {i}/{len(target_indices)})")
                            time.sleep(0.5)
                            if st.session_state.get('step3_stop_requested', False):
                                break
                        if st.session_state.get('step3_stop_requested', False):
                            with log_container:
                                st.warning(f"已收到停止請求，終止剩餘 {len(target_indices) - i} 個案例。")
                            break
                        group_df = source_df[source_df['IssueIndex_Clean'] == idx]
                        
                        # 取得基本資訊
                        issue_key = None
                        if 'Jira Issue Key' in group_df.columns:
                            val = group_df.iloc[0]['Jira Issue Key']
                            if pd.notna(val) and str(val).strip() != "":
                                issue_key = str(val).strip()
                        summary = group_df.iloc[0].get('summary', 'Unknown')
                        
                        # 更新狀態
                        status_text.text(f"正在處理 ({i+1}/{len(target_indices)}): {summary}")
                        
                        try:
                            payload = generate_payload(group_df, project_key, mode=mode_key)

                            # 讀取 Step3 的選項（由 Step3 控制）
                            dry_run_flag = dry_run_override if dry_run_override is not None else st.session_state.get('step3_dry_run', False)
                            # 預設為顯示 Payload（不再以 checkbox 控制）
                            show_payload_flag = True if show_payload_override is None else show_payload_override

                            # 執行上傳
                            success, msg, method = send_to_jira(issue_key, payload, jira_url, auth_b64, verify_ssl, dry_run_flag, mode=mode_key)

                            # 寫入 Log
                            with log_container:
                                if success:
                                    st.success(f"[{idx}] {summary} -> {msg}")
                                else:
                                    st.error(f"[{idx}] {summary} -> {msg}")

                                if show_payload_flag:
                                    with st.expander("Payload"):
                                        st.json(payload)
                            
                            results.append({
                                "IssueIndex": idx,
                                "Jira Key": msg if success else issue_key,
                                "Summary": summary,
                                "Status": "Success" if success else "Failed",
                                "Message": msg
                            })
                            
                        except Exception as e:
                            with log_container:
                                st.error(f"[{idx}] Payload Error: {e}")
                            results.append({"IssueIndex": idx, "Status": "Error", "Message": str(e)})
                        progress_bar.progress((i + 1) / len(target_indices))
                    
                    # 執行結束，清除執行旗標
                    st.session_state['step3_running'] = False
                    st.session_state['step3_paused'] = False
                    st.session_state['step3_stop_requested'] = False

                    if results:
                        success_count = sum(1 for r in results if r.get("Status") == "Success")
                        failed_count = len(results) - success_count
                        st.success("批次作業完成！")
                        st.info(f"本次共 {len(results)} 筆，成功 {success_count} 筆，失敗 {failed_count} 筆。")
                        result_df = pd.DataFrame(results)
                        csv = result_df.to_csv(index=False).encode('utf-8-sig')
                        download_counter = st.session_state.get('download_key_counter', 0) + 1
                        st.session_state['download_key_counter'] = download_counter
                        download_key = f"download_report_{mode_key}_{download_counter}"
                        st.download_button("📥 下載執行報告 (CSV)", csv, "jira_upload_report.csv", "text/csv", key=download_key)

                # --- Tab 1: 新增 ---
                with tab_create:
                    render_review_tab("CREATE")

                # --- Tab 2: 更新 ---
                with tab_update:
                    render_review_tab("UPDATE")

                

                # --- 4. 批次執行 (獨立於步驟 2) ---
            with st.container(border=True):
                st.markdown("#### 🚀 步驟 3: 批次執行")
                st.info("說明：請在此步驟中啟動批次新增或更新作業。您可以選擇模擬執行以預覽 Payload，或直接開始執行。執行期間可暫停或停止作業。")
                # Step3 控制：模擬執行按鈕放在左側，開始按鈕放在右側；Payload 永遠顯示

                # 單一合併按鈕：開始批次新增/更新（先執行 CREATE，接著執行 UPDATE）
                create_indices = st.session_state.get("preview_CREATE_unique_indices", [])
                create_df = st.session_state.get("preview_CREATE_current_df", pd.DataFrame())
                create_has_warnings = st.session_state.get("preview_CREATE_has_warnings", False)
                create_confirmed = st.session_state.get("preview_CREATE_warnings_confirmed", False)
                create_can_proceed = st.session_state.get("preview_CREATE_can_proceed", False)

                update_indices = st.session_state.get("preview_UPDATE_unique_indices", [])
                update_df = st.session_state.get("preview_UPDATE_current_df", pd.DataFrame())
                update_has_warnings = st.session_state.get("preview_UPDATE_has_warnings", False)
                update_confirmed = st.session_state.get("preview_UPDATE_warnings_confirmed", False)
                update_can_proceed = st.session_state.get("preview_UPDATE_can_proceed", False)

                # 顯示總覽（固定高度/文字，避免跳動）
                st.caption(f"CREATE：{len(create_indices)} 個、UPDATE：{len(update_indices)} 個")

                # 允許啟動條件：
                # - create 或 update 預檢通過（create_can_proceed / update_can_proceed），
                # - 或有 warnings 且使用者已確認 warnings
                start_allowed = (
                    (create_can_proceed or (create_has_warnings and create_confirmed))
                    or (update_can_proceed or (update_has_warnings and update_confirmed))
                ) and not st.session_state.get('step3_running', False)
                cols_buttons = st.columns([1,2])
                with cols_buttons[0]:
                    if st.button("模擬執行 (Dry Run)", key="btn_STEP3_DRY", disabled=not start_allowed):
                        st.session_state['step3_running'] = True
                        st.session_state['step3_paused'] = False
                        st.session_state['step3_stop_requested'] = False
                        # Dry run: 強制 dry_run=True 且顯示 payload
                        if create_indices:
                            run_batch_process("CREATE", create_indices, create_df, dry_run_override=True, show_payload_override=True)
                        if update_indices:
                            run_batch_process("UPDATE", update_indices, update_df, dry_run_override=True, show_payload_override=True)
                with cols_buttons[1]:
                    if st.button("開始批次新增/更新", type="primary", key="btn_STEP3_ALL", disabled=not start_allowed):
                        st.session_state['step3_running'] = True
                        st.session_state['step3_paused'] = False
                        st.session_state['step3_stop_requested'] = False
                        # 先執行 CREATE 再執行 UPDATE
                        if create_indices:
                            run_batch_process("CREATE", create_indices, create_df)
                        if update_indices:
                            run_batch_process("UPDATE", update_indices, update_df)

                # 全域控制（在 running 時顯示）
                if st.session_state.get('step3_running', False):
                    cols = st.columns([1,1,1])
                    with cols[0]:
                        if not st.session_state.get('step3_paused', False):
                            if st.button("暫停", key="btn_pause_all"):
                                st.session_state['step3_paused'] = True
                        else:
                            if st.button("繼續", key="btn_resume_all"):
                                st.session_state['step3_paused'] = False
                    with cols[1]:
                        if st.button("停止", key="btn_stop_all"):
                            st.session_state['step3_stop_requested'] = True
                    with cols[2]:
                        st.markdown("**執行中...**")

        except Exception as e:
            st.error(f"處理失敗: {e}")

if __name__ == "__main__":
    main()
