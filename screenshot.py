"""
Standalone Screenshot Tool.
"""
import yaml
import subprocess
from pathlib import Path


def main():
    project_root = Path(__file__).resolve().parent
    config_path = project_root / "config" / "settings.yaml"

    with open(config_path, 'r', encoding='utf-8') as f:
        settings = yaml.safe_load(f) or {}

    adb_path = settings.get("adb_path", "adb")
    output_path = project_root / settings.get("screenshot_path", "Screenshots/screen.png")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    device_address = settings.get("device_ip", "127.0.0.1:5555")

    subprocess.run(
        [adb_path, "connect", device_address],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    with open(output_path, "wb") as f:
        subprocess.run(
            [adb_path, "-s", device_address, "exec-out", "screencap", "-p"],
            stdout=f,
            check=True,
        )


if __name__ == "__main__":
    main()
