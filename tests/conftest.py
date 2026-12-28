"""The database for tests that need one: BALLSTATS_TEST_DSN (an empty database) or a throwaway Postgres."""
import glob
import os
import shutil
import subprocess
import tempfile

import pytest


@pytest.fixture(scope="session")
def dsn():
    if os.environ.get("BALLSTATS_TEST_DSN"):
        yield os.environ["BALLSTATS_TEST_DSN"]
        return
    found = shutil.which("initdb") or next(iter(sorted(glob.glob("/usr/lib/postgresql/*/bin/initdb"), reverse=True)), None)
    if not found:
        pytest.skip("no Postgres: install it or set BALLSTATS_TEST_DSN")
    home = tempfile.mkdtemp(prefix="hoopdex-test-")
    data, pg_ctl = os.path.join(home, "data"), os.path.join(os.path.dirname(found), "pg_ctl")
    user = {}
    if os.geteuid() == 0:                           # Postgres refuses to run as root
        shutil.chown(home, "postgres")
        user = {"user": "postgres"}

    def run(*cmd):
        subprocess.run(cmd, check=True, cwd=home, stdout=subprocess.DEVNULL, **user)

    try:
        run(found, "-D", data, "-U", "ballstats", "--auth=trust", "--no-sync")
        run(pg_ctl, "-D", data, "-w", "-l", os.path.join(home, "log"), "-o", f"-c listen_addresses='' -c fsync=off -k {home}", "start")
        try:
            yield f"host={home} user=ballstats dbname=postgres"
        finally:
            run(pg_ctl, "-D", data, "-m", "immediate", "stop")
    finally:
        shutil.rmtree(home, ignore_errors=True)
