"""Entry point of the packaged desktop app ("Multicam Viewer"): see multicam/__main__.py."""
import os
import sys

# The Python inside a Mac app looks for certificates where the building machine had them: the Mac's own are used
if sys.platform == "darwin" and os.path.isfile("/etc/ssl/cert.pem"):
    os.environ.setdefault("SSL_CERT_FILE", "/etc/ssl/cert.pem")

from multicam.__main__ import main  # noqa: E402

if __name__ == "__main__":
    main()
