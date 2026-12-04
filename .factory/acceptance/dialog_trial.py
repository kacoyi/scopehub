"""Build the candidate's offline Linux desktop and inspect both native dialogs."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def run(argv, env=None):
    subprocess.run(argv, env=env, stdout=sys.stderr, check=True)


def build(pinned, destination):
    """Each verification starts from a fresh bundle. The first protected example builds it."""
    run(["sha256sum", "-c", str(pinned / "lock-sha256")])
    run(["tar", "xf", str(pinned / "linux-node-modules.tar")])
    uv = str(pinned / "uv")
    run([uv, "venv", "--python", "/usr/bin/python3", ".venv"])
    run([uv, "pip", "install", "--offline", "--no-index", *map(str, sorted((pinned / "wheels").glob("*.whl")))])
    with tempfile.TemporaryDirectory() as cargo:
        run(["tar", "xf", str(pinned / "linux-registry.tar"), "-C", cargo])
        env = {**os.environ, "PATH": "/usr/local/bin:/usr/local/cargo/bin:/usr/bin:/bin",
               "CARGO_NET_OFFLINE": "true", "CARGO_HOME": cargo, "CARGO_PROFILE_DEV_DEBUG": "0",
               "CARGO_BUILD_JOBS": "4", "CARGO_INCREMENTAL": "0", "RUSTUP_HOME": "/usr/local/rustup",
               "CARGO_TARGET_DIR": str(Path(cargo) / "target")}
        env.pop("RUSTC_WRAPPER", None)
        run(["pnpm", "desktop:build", "--debug"], env)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(Path(cargo) / "target/debug/scopehub-desktop", destination)


def main():
    [theme] = sys.argv[1:]
    binary = Path(".factory-artifacts/deliverables/scopehub-desktop").resolve()
    if theme == "light":
        build(Path("/opt/scopehub-pinned"), binary)
    elif theme != "dark":
        raise ValueError(theme)
    # The document portal may retain a FUSE mount until the session is destroyed.
    # This run-private directory belongs to the ephemeral verifier's filesystem.
    runtime = tempfile.mkdtemp(prefix="scopehub-xdg-")
    with tempfile.TemporaryDirectory() as home:
        run(["xvfb-run", "-a", "--server-args=-screen 0 1600x1000x24 -nolisten tcp", "dbus-run-session", "--",
             "python3", str(Path(__file__).with_name("dialog_webdriver.py")), theme, str(binary)],
            {**os.environ, "HOME": home, "XDG_RUNTIME_DIR": runtime, "TZ": "UTC", "LANG": "C.UTF-8",
             "WEBKIT_DISABLE_DMABUF_RENDERER": "1", "LIBGL_ALWAYS_SOFTWARE": "1", "GDK_BACKEND": "x11"})
    print(f"{theme} passed")


if __name__ == "__main__":
    main()
