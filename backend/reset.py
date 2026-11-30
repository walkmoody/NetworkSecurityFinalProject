"""Delete the local account and the knowledge base, after the account password is typed in.

Run from the repository root with the backend stopped:
    backend/.venv/bin/python -m backend.reset      (or ./run.sh --reset)

Removes local_auth/ (the username and password hash) and vector_db/ (ChromaDB and the
document approval manifest). Course documents in data/ are kept. The next ./run.sh asks
you to approve the documents again and rebuilds the knowledge base, and the web app
asks for a new username and password.
"""

from __future__ import annotations

import getpass
import shutil
import socket
import sys
import time

from backend import auth
from rag_pipeline.embeddings import DB_PATH

MAX_ATTEMPTS = 3
FAILURE_DELAY = 2  # seconds after each wrong password
BACKEND_ADDRESS = ("127.0.0.1", 8000)


def backend_running() -> bool:
    try:
        with socket.create_connection(BACKEND_ADDRESS, timeout=0.5):
            return True
    except OSError:
        return False


def _remove(path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def reset(read_password=getpass.getpass, out=print) -> int:
    if not sys.stdin.isatty():
        out("Reset must be run in an interactive terminal.")
        return 1
    if not auth.is_configured():
        out("No account is set up, so there is nothing to reset.")
        return 1
    record = auth.load_credentials()
    if record is None:
        out(f"{auth.credentials_file()} is damaged. Delete {auth.AUTH_DIR} by hand to start over.")
        return 1
    if backend_running():
        out("The backend is running on 127.0.0.1:8000. Stop it (Ctrl+C in ./run.sh) and try again.")
        return 1

    out("This permanently deletes:")
    out(f"  - the account '{record['username']}' ({auth.AUTH_DIR})")
    out(f"  - the knowledge base and document approvals ({DB_PATH})")
    out("Course documents in data/ are kept.")
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            # getpass reads from the terminal without echoing the password.
            password = read_password("Password for this account (Ctrl+C to cancel): ")
        except (EOFError, KeyboardInterrupt):
            out("\nCancelled. Nothing was deleted.")
            return 1
        if auth.check_password(password, record):
            break
        time.sleep(FAILURE_DELAY)
        out(f"Incorrect password ({attempt}/{MAX_ATTEMPTS}).")
    else:
        out("Too many incorrect passwords. Nothing was deleted.")
        return 1

    # Delete the knowledge base first: if that fails, the account remains and reset can be retried.
    _remove(DB_PATH)
    _remove(auth.AUTH_DIR)
    out("Reset complete. Run ./run.sh to approve documents, rebuild, and create a new account.")
    return 0


if __name__ == "__main__":
    sys.exit(reset())
