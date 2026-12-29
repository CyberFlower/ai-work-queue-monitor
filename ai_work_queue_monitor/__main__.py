import argparse
import ipaddress
import re
import sys
from datetime import datetime
from pathlib import Path

from .core.http import Server
from .sources import build


def allowed(address):
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def allowed_host(header, client_ip):
    found = re.fullmatch(r"(?:localhost|127\.0\.0\.1)(?::([0-9]{1,5}))?", header, re.I | re.ASCII)
    return allowed(client_ip) and bool(found) and 1 <= int(found[1] or 80) <= 65535


def main():
    parser = argparse.ArgumentParser(description="작업과 결정의 흐름을 봅니다.")
    parser.add_argument("--project-dir", type=Path, default=Path.cwd())
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        page = build(args.project_dir, datetime.now())
        errors = [error for section in page.errors.values() for error in section]
        if errors:
            print(*errors, sep="\n", file=sys.stderr)
            return 1
        print("등록 검사 통과")
        return 0
    if not 0 <= args.port <= 65535:
        parser.error("포트는 0~65535여야 합니다.")
    with Server(("127.0.0.1", args.port), args.project_dir, build, datetime.now, allowed, allowed_host) as server:
        print(f"http://127.0.0.1:{server.server_address[1]}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
