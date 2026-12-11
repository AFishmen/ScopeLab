"""Read-only discovery and identity check for installation and bench validation."""
import argparse
from contextlib import closing
import sys

from scopeapp.session import discover, normalize_resource, resource_manager


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resource", nargs="?", help="IPv4 address or VISA resource")
    parser.add_argument("--backend", choices=("@py", "@ivi"), default="@ivi" if sys.platform == "win32" else "@py")
    args = parser.parse_args()
    try:
        if not args.resource:
            resources = discover(args.backend)
            for resource in resources:
                print(resource)
            if not resources:
                print("No VISA INSTR resources found. Try a known LAN IP address.")
            return 0
        with closing(resource_manager(args.backend)) as manager:
            with closing(manager.open_resource(normalize_resource(args.resource), open_timeout=5000)) as instrument:
                instrument.timeout = 5000
                instrument.write_termination = "\n"
                instrument.read_termination = None
                print(instrument.query("*IDN?").strip())
        return 0
    except Exception as exc:
        print(f"VISA error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
