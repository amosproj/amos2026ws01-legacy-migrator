"""Drop root privileges to the host UID/GID before starting the API process."""

from __future__ import annotations

import grp
import os
import pwd
import sys
from pathlib import Path


def _runtime_identity() -> tuple[int, int, str, Path]:
    try:
        uid = int(os.environ["SUNSETTRACKER_UID"])
        gid = int(os.environ["SUNSETTRACKER_GID"])
    except (KeyError, ValueError) as error:
        raise SystemExit("SUNSETTRACKER_UID and SUNSETTRACKER_GID must be numeric.") from error
    if uid <= 0 or gid < 0:
        raise SystemExit("SUNSETTRACKER_UID must be positive and SUNSETTRACKER_GID non-negative.")
    if os.geteuid() != 0:
        raise SystemExit("Root is required to prepare the tester runtime identity.")

    home = Path(f"/tmp/sunsettracker-{uid}")
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chown(home, uid, gid)
    os.chmod(home, 0o700)

    try:
        grp.getgrgid(gid)
    except KeyError:
        group_name = f"sunsettracker-{gid}"
        with Path("/etc/group").open("a", encoding="utf-8") as groups:
            groups.write(f"{group_name}:x:{gid}:\n")

    try:
        name = pwd.getpwuid(uid).pw_name
    except KeyError:
        name = f"sunsettracker-{uid}"
        with Path("/etc/passwd").open("a", encoding="utf-8") as users:
            users.write(
                f"{name}:x:{uid}:{gid}:SunsetTracker runtime user:{home}:/usr/sbin/nologin\n"
            )
    return uid, gid, name, home


def main() -> None:
    command = sys.argv[1:]
    if not command:
        raise SystemExit("A backend command is required.")

    uid, gid, name, home = _runtime_identity()
    os.environ.update({"HOME": str(home), "USER": name, "LOGNAME": name})
    os.setgroups([gid])
    os.setgid(gid)
    os.setuid(uid)
    os.execvp(command[0], command)


if __name__ == "__main__":
    main()
