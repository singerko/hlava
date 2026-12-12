"""Príkazový riadok: python -m hlava_admin.cli set-password [meno]"""
import argparse
import getpass
import sys

from .core import config
from .core.auth import hash_password
from .core.db import DB


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="hlava-admin")
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("set-password", help="nastaví heslo administrátora")
    sp.add_argument("username", nargs="?", default="admin")
    sp.add_argument("--stdin", action="store_true", help="heslo načítaj zo stdin (1 riadok)")
    a = p.parse_args(argv)

    if a.cmd == "set-password":
        config.ensure_data_dir()
        if a.stdin:
            pw = sys.stdin.readline().rstrip("\n")
        else:
            pw = getpass.getpass("Nové heslo: ")
            if pw != getpass.getpass("Zopakuj heslo: "):
                print("Heslá sa nezhodujú.", file=sys.stderr)
                return 1
        if len(pw) < 8:
            print("Heslo musí mať aspoň 8 znakov.", file=sys.stderr)
            return 1
        DB().set_password_hash(a.username, hash_password(pw))
        print(f"Heslo pre používateľa '{a.username}' nastavené ({config.DB_PATH}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
