"""Inspect both dialogs in the native desktop with the Linux Tauri driver."""

import base64
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError, HTTPError
from urllib.request import Request, urlopen


def free_port():
    with closing(socket.socket()) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Desktop:
    def __init__(self, port):
        self.root = f"http://127.0.0.1:{port}"
        self.session = ""

    def request(self, method, path, data=None):
        payload = json.dumps(data).encode() if data is not None else None
        req = Request(self.root + self.session + path, data=payload, method=method,
                      headers={"Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=25) as response:
                return json.load(response)["value"]
        except HTTPError as exc:
            raise RuntimeError(exc.read().decode()) from exc

    def js(self, script, *args):
        return self.request("POST", "/execute/sync", {"script": script, "args": list(args)})

    def until(self, predicate):
        for _ in range(80):
            value = predicate()
            if value:
                return value
            time.sleep(0.12)
        raise RuntimeError("Timed out waiting for native UI: " + self.js("return document.body.innerText.slice(0,900)"))

    def button(self, label):
        return self.until(lambda: self.js("""return [...document.querySelectorAll('button')].find(e =>
            e.getClientRects().length && !e.disabled && [e.ariaLabel,e.title,e.textContent.trim()].includes(arguments[0]))""", label))

    def click(self, label):
        element = self.button(label)
        self.request("POST", "/element/" + next(iter(element.values())) + "/click", {})
        return element

    def key(self, key):
        self.request("POST", "/actions", {"actions": [{"type":"key","id":"keyboard","actions":[
            {"type":"keyDown","value": key},{"type":"keyUp","value": key}]}]})

    def activate(self, label):
        element = self.button(label)
        self.js("arguments[0].focus()", element)
        self.key("\ue007")
        return element

    def inspect(self, label):
        button = self.button(label)
        self.js("arguments[0].focus()", button)
        return self.js("""const b=arguments[0], s=getComputedStyle(b);
            let e=b.parentElement;
            while(e && getComputedStyle(e).backgroundColor==='rgba(0, 0, 0, 0)')e=e.parentElement;
            return {surface:e && getComputedStyle(e).backgroundColor,
                color:s.color, background:s.backgroundColor, theme:getComputedStyle(b.closest('dialog')).colorScheme,
                focus:document.activeElement===b, outline:s.outlineStyle, ring:s.outlineColor, offset:s.outlineOffset, width:s.outlineWidth}""", button)

    def shot(self):
        data = base64.b64decode(self.request("GET","/screenshot"), validate=True)
        assert data.startswith(b"\x89PNG\r\n\x1a\n")
        return data


def contrast(style):
    def luminance(rgb):
        channels = [int(x.strip())/255 for x in rgb.removeprefix("rgb(").removesuffix(")").split(",")]
        linear = [s/12.92 if s <= .04045 else ((s+.055)/1.055)**2.4 for s in channels]
        return sum(weight * value for weight, value in zip((.2126,.7152,.0722), linear, strict=True))
    dark, light = sorted(map(luminance, (style["color"],style["background"])))
    return (light+.05)/(dark+.05)


def exercise(ui, theme):
    assert ui.js("return location.href").startswith(("tauri:", "http://tauri.localhost","https://tauri.localhost"))
    ui.click("Open offline sample")
    # The toolbar re-renders while the native worker opens the sample.
    # Wait for the loaded bars and the active layout before interacting with it.
    ui.until(lambda: ui.js("""return document.body.innerText.includes('History ready')
        && [...document.querySelectorAll('button')].some(b => b.textContent.trim()==='Edit layout' && !b.disabled)
        && !!document.querySelector('[aria-label="Price chart"] canvas')"""))
    ui.click("Edit layout")
    ui.until(lambda: ui.js("return !!document.querySelector('dialog.layout-dialog[open]')"))
    ui.js("""const name = [...document.querySelectorAll('dialog[open] label')].find(x=>x.textContent.includes('Layout name')).querySelector('input');
        const theme = [...document.querySelectorAll('dialog[open] label')].find(x=>x.firstChild.textContent.trim()==='Theme').querySelector('select');
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(name,'Dialog acceptance');
        name.dispatchEvent(new Event('input',{bubbles:true}));
        theme.value=arguments[0]; theme.dispatchEvent(new Event('change',{bubbles:true}));""", theme)
    ui.activate("Preview layout")
    ui.button("Apply layout")
    if theme == "dark":
        ui.activate("Discard preview")
        ui.until(lambda: ui.js("return !document.querySelector('.layout-review button')"))
    else:
        ui.activate("Apply layout")
    ui.until(lambda: ui.js("return document.querySelector('main.workstation')?.dataset.layoutTheme") == theme)
    opener = ui.activate("Settings")
    settings = ui.inspect("Choose local CSV folder")
    settings_bytes = ui.shot()
    ui.key("\ue00c")
    returned = ui.until(lambda: ui.js("return !document.querySelector('dialog.chart-settings[open]')"))
    settings_focus = ui.js("return document.activeElement===arguments[0]", opener)
    layout = ui.activate("Edit layout")
    editor = ui.inspect("Preview layout")
    editor_bytes = ui.shot()
    ui.key("\ue00c")
    ui.until(lambda: ui.js("return !document.querySelector('dialog.layout-dialog[open]')"))
    layout_focus = ui.js("return document.activeElement===arguments[0]", layout)
    observation = dict(theme=theme, settings=settings, layout=editor, settings_focus=settings_focus,
                       layout_focus=layout_focus, contrast=[contrast(settings), contrast(editor)])
    print(json.dumps(observation), file=sys.stderr)
    data = settings_bytes if theme == "light" else editor_bytes
    destination = Path(".factory-artifacts/screenshots") / (theme + ".png")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)
    for measured in (settings, editor):
        assert measured["theme"] == theme and measured["focus"] and contrast(measured) >= 4.5, measured
        assert measured["outline"] != "none" and measured["width"] != "0px", measured
        assert float(measured["offset"].removesuffix("px")) >= 0, measured
        assert contrast({"color": measured["ring"], "background": measured["surface"]}) >= 3.0, measured
    assert returned and settings_focus and layout_focus, observation
    assert settings["ring"] == editor["ring"] and settings["offset"] == editor["offset"], observation
    assert settings["background"] == editor["background"] and settings["color"] == editor["color"], observation
    Path(os.environ["FACTORY_CAPTURE_RECEIPT"]).write_text(sha256(data).hexdigest())


def main():
    theme, binary = sys.argv[1:]
    port = free_port()
    ui = Desktop(port)
    cmd = ["/usr/local/cargo/bin/tauri-driver", "--port", str(port), "--native-port", str(free_port())]
    with subprocess.Popen(cmd, stdout=sys.stderr, stderr=sys.stderr) as driver:
        try:
            for _ in range(80):
                try:
                    if ui.request("GET", "/status")["ready"]:
                        break
                except (URLError, ConnectionError):
                    time.sleep(.1)
            session = ui.request("POST", "/session", {"capabilities":{"alwaysMatch":{"tauri:options":{"application":binary}}}})
            ui.session = "/session/" + session["sessionId"]
            ui.request("POST", "/window/rect", {"width":1366,"height":900,"x":0,"y":0})
            exercise(ui, theme)
        finally:
            if ui.session:
                ui.request("DELETE","")
            driver.terminate()


if __name__ == "__main__":
    main()
