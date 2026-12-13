"""A tiny read-only Git server for the in-cluster GitOps demo.

Argo CD clones this repository over smart HTTP, the same way it would clone GitHub.
Releases are made by committing to /srv/outage.git from inside the pod (see scripts/e2e-gitops.sh).
"""
from dulwich.repo import Repo
from dulwich.server import DictBackend
from dulwich.web import make_server, make_wsgi_chain

REPO = "/srv/outage.git"

if __name__ == "__main__":
    backend = DictBackend({b"/outage.git": Repo(REPO)})
    print("serving", REPO, "at http://0.0.0.0:8080/outage.git", flush=True)
    make_server("0.0.0.0", 8080, make_wsgi_chain(backend)).serve_forever()
