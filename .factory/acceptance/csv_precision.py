"""Publish a synthetic CSV with the native importer and inspect it in the desktop."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import traceback
from urllib.error import URLError
from uuid import uuid4

from dialog_webdriver import Desktop, free_port


PRICE = "1234567890123456.25"
VOLUME = "1000000000000000128"
CSV = (
    "Symbol,Date,Open,High,Low,Close,Volume\n"
    "000731,2026-04-14,10.10,10.10,10.10,10.10,\n"
    f"000731,2026-04-15,{PRICE},{PRICE},{PRICE},{PRICE},{VOLUME}\n"
)
MAPPING = {
    "version": 1, "revision": "precision-trial", "encoding": "utf-8", "delimiter": ",",
    "record_kind": "native_ohlcv", "timestamp_convention": "bar_start", "volume_semantics": "per_bar",
    "instrument_kind": "equity", "venue": "TEST-SH", "timeframe": "1d", "calendar_id": "synthetic-cash-v1",
    "session_scope": "day", "timezone": "Asia/Shanghai", "quantity_unit": "shares", "price_adjustment": "raw",
    "timestamp_format": "%Y-%m-%d", "trading_day_format": "%Y-%m-%d", "daily_start_time": "09:30:00",
    "columns": {"symbol": "Symbol", "timestamp": "Date", "trading_day": "Date", "open": "Open",
                "high": "High", "low": "Low", "close": "Close", "volume": "Volume"},
}


def publish(bridge, data_dir, folder):
    folder.mkdir(mode=0o700)
    source = folder / "two-bars.csv"
    source.write_bytes(CSV.encode())
    data_dir.mkdir(parents=True, mode=0o700)
    with subprocess.Popen([bridge, data_dir, folder, "--workspace"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as proc:
        def call(command, args):
            proc.stdin.write(json.dumps({"command": command, "args": args}) + "\n")
            proc.stdin.flush()
            reply = json.loads(proc.stdout.readline())
            if "error" in reply:
                raise RuntimeError(f"{command} {args.get('operation', '')}: {reply['error']}")
            return reply["result"]

        def operation(name, **payload):
            return call("execute_operation", {"operation": "market." + name, "requestId": str(uuid4()),
                                              "payload": {"version": 1, **payload}})

        try:
            catalog = call("choose_local_csv_folder", {})
            file = {"folder_id": catalog["folder_id"], "file_id": catalog["files"][0]["file_id"],
                    "expected_sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
            preview = operation("previewLocalImport", **file, mapping=MAPPING, row_limit=8)
            if not any(row.get("normalized") for row in preview["preview"]["rows"]):
                raise RuntimeError("CSV preview has no normalized bars")
            saved = operation("saveLocalImportMapping", **file, mapping=MAPPING, row_limit=8)
            revision = operation("publishLocalImport", **file, review_revision=saved["record"]["review_revision"])
            return revision["revision"]["revision_id"]
        finally:
            proc.stdin.close()


def inspect(ui, revision):
    if not ui.js("return location.origin").startswith(("tauri://localhost", "http://tauri.localhost",
                                                       "https://tauri.localhost")):
        raise RuntimeError("Expected the embedded desktop")
    ui.click("Open published CSV")
    entry = ui.until(lambda: ui.js("""return [...document.querySelectorAll('dialog[open] button')].find(
      b => !b.disabled && b.innerText.includes('Open two-bars.csv') && b.innerText.includes(arguments[0]))""", revision[:8]))
    ui.js("arguments[0].focus()", entry)
    ui.key("\ue007")
    summary = ui.until(lambda: ui.js("""return [...document.querySelectorAll('dialog[open] summary')].find(
      el => el.textContent.trim()==='Source rows (2)')"""))
    ui.js("if (!arguments[0].parentElement.open) arguments[0].click()", summary)
    closes = ui.until(lambda: ui.js("""const table=document.querySelector('dialog[open] table[aria-label="Published source rows"]');
      if (!table || table.tBodies[0].rows.length!==2) return null;
      const col=[...table.tHead.rows[0].cells].findIndex(c=>c.textContent.trim()==='Close');
      return [...table.tBodies[0].rows].map(row=>row.cells[col].textContent.trim())"""))
    legend = ui.until(lambda: ui.js("""const el=document.querySelector('[aria-label="Frozen local CSV chart"] [aria-label="Selected bar"]');
      if (!el || !el.innerText.includes('2026-04-15')) return null;
      return Object.fromEntries([...el.querySelectorAll('span')].filter(s=>s.querySelector('b')).map(
        s=>[s.firstChild.textContent.trim(),s.querySelector('b').textContent.trim()]))"""))
    ui.activate("Share selected bar")
    def status(prefix):
        return ui.js("""return [...document.querySelectorAll('dialog[open] [role=status]')].map(
          el=>el.textContent.trim()).find(t=>t.startsWith(arguments[0]))""", prefix)
    selected = ui.until(lambda: status("Shared bar"))
    ui.activate("Inspect shared bar")
    inspected = ui.until(lambda: status("2026-04-15"))
    print(json.dumps({"revision": revision, "source_closes": closes, "legend": legend,
                      "selected": selected, "inspection": inspected}), file=sys.stderr, flush=True)
    data = ui.shot()
    screenshot = Path(".factory-artifacts/screenshots/precision.png")
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    screenshot.write_bytes(data)
    Path(os.environ["FACTORY_CAPTURE_RECEIPT"]).write_text(hashlib.sha256(data).hexdigest())
    assert closes == ["10.1", PRICE], f"Published source closes: {closes}"
    assert "2026-04-15 01:30:00 UTC" in selected and inspected.startswith("2026-04-15 01:30:00 UTC")
    assert (legend["C"], legend["Volume"], inspected.rsplit(" ", 1)[-1]) == (PRICE, VOLUME, PRICE), (
        "Selected CSV bar differs between its published source, legend, or shared inspection", legend, inspected)


def desktop(binary, revision):
    port = free_port()
    ui = Desktop(port)
    command = ["/usr/local/cargo/bin/tauri-driver", "--port", str(port), "--native-port", str(free_port())]
    with subprocess.Popen(command, stdout=sys.stderr, stderr=sys.stderr) as driver:
        try:
            for _ in range(80):
                try:
                    if ui.request("GET", "/status")["ready"]:
                        break
                except (URLError, ConnectionError):
                    time.sleep(0.1)
            caps = {"alwaysMatch": {"tauri:options": {"application": str(binary)}}}
            session = ui.request("POST", "/session", {"capabilities": caps})
            ui.session = "/session/" + session["sessionId"]
            ui.request("POST", "/window/rect", {"width": 1366, "height": 900, "x": 0, "y": 0})
            try:
                inspect(ui, revision)
            except RuntimeError:
                print(ui.js("return document.querySelector('dialog[open]')?.innerText.slice(0,2000)"), file=sys.stderr)
                raise
        finally:
            try:
                if ui.session:
                    ui.request("DELETE", "")
            finally:
                driver.terminate()


def main():
    binary = Path(".factory-artifacts/deliverables/scopehub-desktop").resolve()
    if len(sys.argv) > 1:
        desktop(binary, sys.argv[1])
        return
    with tempfile.TemporaryDirectory(prefix="csv-import-build-") as build_dir, tempfile.TemporaryDirectory() as home:
        root = Path(build_dir)
        env = {**os.environ, "PATH": "/usr/local/bin:/usr/local/cargo/bin:/usr/bin:/bin",
               "CARGO_NET_OFFLINE": "true", "CARGO_HOME": str(root), "RUSTUP_HOME": "/usr/local/rustup",
               "CARGO_TARGET_DIR": str(root / "target"), "CARGO_BUILD_JOBS": "4", "CARGO_PROFILE_DEV_DEBUG": "0"}
        env.pop("RUSTC_WRAPPER", None)
        subprocess.run(["tar", "xf", "/opt/scopehub-pinned/linux-registry.tar", "-C", build_dir], check=True)
        subprocess.run(["cargo", "build", "--locked", "--offline", "-p", "scopehub-desktop", "--example",
                        "local_import_bridge", "--features", "portable-test-bridge"], env=env,
                       stdout=sys.stderr, check=True)
        data_home = Path(home) / "data"
        revision = publish(root / "target/debug/examples/local_import_bridge", data_home / "com.scopehub.desktop",
                           Path(home) / "csv")
        runtime = tempfile.mkdtemp(prefix="scopehub-xdg-")
        ui_env = {**os.environ, "HOME": home, "XDG_DATA_HOME": str(data_home), "XDG_RUNTIME_DIR": runtime,
                  "GDK_BACKEND": "x11", "SCOPEHUB_DESKTOP_WORKSPACE_DEV": "1", "LIBGL_ALWAYS_SOFTWARE": "1",
                  "WEBKIT_DISABLE_DMABUF_RENDERER": "1", "LANG": "C.UTF-8", "TZ": "UTC"}
        result = subprocess.run(["xvfb-run", "-a", "--server-args=-screen 0 1600x1000x24 -nolisten tcp",
                                 "dbus-run-session", "--", "python3", __file__, revision], env=ui_env,
                                stdout=sys.stderr)
        if result.returncode:
            raise SystemExit(result.returncode)
    print("precision passed")


if __name__ == "__main__":
    try:
        main()
    except AssertionError:
        raise
    except Exception as exc:
        traceback.print_exc()
        print(f"Native precision check could not run: {exc}", file=sys.stderr)
        raise SystemExit(78) from exc
