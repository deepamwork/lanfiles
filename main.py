#!/usr/bin/env python3
import os
import json
import shutil
import tempfile
import time
from collections import defaultdict, deque

import gradio as gr

UPLOAD_DIR = "uploads"
DATA_FILE = "entries.json"
DELETE_PASSWORD = "mypassword"

# Rate limit: 5 requests per second per IP
RATE_LIMIT = 5
WINDOW_SEC = 1.0
_request_log = defaultdict(deque)

os.makedirs(UPLOAD_DIR, exist_ok=True)

# In-memory cache of items to avoid repeated JSON loads
ITEMS = []


# ---------- Init & storage ----------

def init_items():
    global ITEMS
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                ITEMS = json.load(f)
        except Exception:
            ITEMS = []
    else:
        ITEMS = []


init_items()


def load_items():
    # Always returns the in-memory list
    return ITEMS


def save_items():
    # Persist the in-memory list to disk
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(ITEMS, f, ensure_ascii=False, indent=2)


def build_table_and_status():
    items = load_items()
    table = []
    for i, item in enumerate(items, start=1):
        table.append([i, item["kind"], item["name"], "Click row to download"])
    status = f"Total entries: {len(items)}"
    return table, status


# ---------- Rate limiting per IP ----------

def check_rate_limit(request=None, heavy=True):
    """
    Enforce 5 requests per second per IP for 'heavy' actions.
    If 'request' is None (older Gradio / no injection), do nothing.
    """
    if request is None or not heavy:
        return

    client = getattr(request, "client", None)
    ip = getattr(client, "host", None) or "unknown"

    now = time.time()
    history = _request_log[ip]

    # Drop entries older than WINDOW_SEC
    while history and now - history[0] > WINDOW_SEC:
        history.popleft()

    if len(history) >= RATE_LIMIT:
        raise gr.Error("Too many requests from your IP. Limit is 5 requests per second.")

    history.append(now)


# ---------- Actions ----------

def initial_load(request=None):
    check_rate_limit(request)
    table, status = build_table_and_status()
    return table, status


def manual_refresh(current_table, current_status, request=None):
    # Explicit refresh, always rebuild
    check_rate_limit(request)
    table, status = build_table_and_status()
    return table, status


def add_files(new_files, current_table, current_status, request=None):
    check_rate_limit(request)
    items = load_items()

    # No new files: do nothing, keep current UI, avoid rebuild
    if not new_files:
        return current_table, current_status

    if not isinstance(new_files, list):
        new_files = [new_files]

    for f in new_files:
        if f is None:
            continue

        original_name = os.path.basename(f.name)
        stored_path = os.path.join(UPLOAD_DIR, original_name)

        # Avoid conflicts by appending _1, _2, ...
        base, ext = os.path.splitext(original_name)
        counter = 1
        while os.path.exists(stored_path):
            stored_path = os.path.join(UPLOAD_DIR, f"{base}_{counter}{ext}")
            counter += 1

        # Move instead of copy to avoid extra write
        try:
            shutil.move(f.name, stored_path)
        except Exception:
            # Fallback to copy if move fails for some reason
            shutil.copy(f.name, stored_path)

        items.append({
            "kind": "file",
            "name": os.path.basename(stored_path),
            "path": stored_path,
            "content": None,
        })

    save_items()
    table, base_status = build_table_and_status()

    if hasattr(gr, "Info"):
        gr.Info("Files uploaded")

    return table, f"Files saved permanently. {base_status}"


def add_text(message, current_table, current_status, request=None):
    check_rate_limit(request)
    items = load_items()
    msg = (message or "").strip()

    # Empty text: do nothing, keep current UI, avoid rebuild
    if not msg:
        return current_table, current_status

    first_line = msg.splitlines()[0]
    preview = first_line[:30]
    if len(first_line) > 30 or len(msg) > len(first_line):
        preview += "..."

    items.append({
        "kind": "text",
        "name": preview,
        "path": None,
        "content": msg,
    })

    save_items()
    table, base_status = build_table_and_status()

    if hasattr(gr, "Info"):
        gr.Info("Message added")

    return table, f"Text saved. {base_status}"


def download_from_row(evt: gr.SelectData, request=None):
    """
    Triggered when user clicks a cell in the table.
    Uses the clicked row index to decide what to download.
    """
    # Treat downloads as light: don't spam the limiter
    check_rate_limit(request, heavy=False)

    row_index = evt.index[0]  # zero based
    items = load_items()

    if row_index < 0 or row_index >= len(items):
        return None

    item = items[row_index]

    if item["kind"] == "file":
        return item["path"]

    # For text entries, generate a temporary txt file
    fd, tmp_path = tempfile.mkstemp(suffix=".txt", text=True)
    with os.fdopen(fd, "w", encoding="utf-8") as tmp:
        tmp.write(item["content"] or "")
    return tmp_path


def delete_single(row_number, password, current_table, current_status, request=None):
    check_rate_limit(request)
    items = load_items()

    try:
        idx = int(row_number) - 1
    except (ValueError, TypeError):
        table, base_status = build_table_and_status()
        return table, f"Invalid row number. {base_status}"

    if password != DELETE_PASSWORD:
        table, base_status = build_table_and_status()
        return table, f"Incorrect password. {base_status}"

    if idx < 0 or idx >= len(items):
        table, base_status = build_table_and_status()
        return table, f"Row not found. {base_status}"

    item = items.pop(idx)

    if item["kind"] == "file" and item["path"] and os.path.exists(item["path"]):
        try:
            os.remove(item["path"])
        except Exception:
            pass

    save_items()
    table, base_status = build_table_and_status()
    return table, f"Removed {item['name']}. {base_status}"


def delete_all(password, current_table, current_status, request=None):
    check_rate_limit(request)
    items = load_items()

    if password != DELETE_PASSWORD:
        table, base_status = build_table_and_status()
        return table, f"Incorrect password. Nothing removed. {base_status}"

    # Remove files on disk
    for item in list(items):
        if item["kind"] == "file" and item["path"] and os.path.exists(item["path"]):
            try:
                os.remove(item["path"])
            except Exception:
                pass

    # Clear the in-memory list
    items.clear()
    save_items()

    # Clear uploads directory
    for name in os.listdir(UPLOAD_DIR):
        path = os.path.join(UPLOAD_DIR, name)
        if os.path.isfile(path):
            try:
                os.remove(path)
            except Exception:
                pass

    table, base_status = build_table_and_status()
    return table, f"All entries removed. {base_status}"


# ---------- UI ----------

with gr.Blocks(title="LAN File Share") as demo:
    gr.Markdown("## LAN File and Text Share")
    gr.Markdown(
        "Click any row in the table to download that entry. "
        "Files are stored in the `uploads/` folder on the host machine."
    )

    entries_table = gr.Dataframe(
        headers=["#", "Type", "Name", "Action"],
        datatype=["number", "str", "str", "str"],
        row_count=(0, "dynamic"),
        col_count=4,
        interactive=False,
    )

    refresh_btn = gr.Button("Refresh entries")

    download_output = gr.File(label="Download")
    status = gr.Markdown()

    with gr.Tabs():
        with gr.Tab("Add"):
            upload = gr.File(label="Upload files", file_count="multiple")
            text_message = gr.Textbox(label="Add text", lines=3)
            add_text_btn = gr.Button("Add text")

        with gr.Tab("Remove"):
            gr.Markdown("Remove a single entry by row number or remove everything.")
            row_number = gr.Number(
                label="Row number to remove",
                precision=0,
                minimum=1,
            )
            delete_password = gr.Textbox(
                label="Password",
                type="password",
                placeholder="Enter password to remove",
            )
            delete_one_btn = gr.Button("Remove selected row")
            delete_all_btn = gr.Button("Remove ALL entries")

    # Initial load
    demo.load(
        fn=initial_load,
        inputs=None,
        outputs=[entries_table, status],
    )

    # Manual refresh (for other clients to sync with latest)
    refresh_btn.click(
        fn=manual_refresh,
        inputs=[entries_table, status],
        outputs=[entries_table, status],
    )

    # Add files
    upload.upload(
        fn=add_files,
        inputs=[upload, entries_table, status],
        outputs=[entries_table, status],
    )

    # Add text
    add_text_btn.click(
        fn=add_text,
        inputs=[text_message, entries_table, status],
        outputs=[entries_table, status],
    )

    # Click row to download
    entries_table.select(
        fn=download_from_row,
        inputs=None,
        outputs=download_output,
    )

    # Remove single entry
    delete_one_btn.click(
        fn=delete_single,
        inputs=[row_number, delete_password, entries_table, status],
        outputs=[entries_table, status],
    )

    # Remove all entries
    delete_all_btn.click(
        fn=delete_all,
        inputs=[delete_password, entries_table, status],
        outputs=[entries_table, status],
    )


if __name__ == "__main__":
    demo.launch(server_name="0.0.0.0", server_port=7860)
