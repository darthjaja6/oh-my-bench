# Drop-in runtime stack `oh-my-bench-python:1` (`FROM oh-my-bench-python:1` in task Dockerfiles).
# To add another stack, drop `<stack>.Dockerfile` in this directory (referenced as
# `FROM oh-my-bench-<stack>:1`). Every runtime image must include Python 3.10+, git (with
# `safe.directory = "*"`), curl, ca-certificates, and `CMD ["sleep", "infinity"]`.
FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 DEBIAN_FRONTEND=noninteractive
# force-unsafe-io: dpkg's fsync calls can hang on some overlay filesystems.
RUN echo force-unsafe-io > /etc/dpkg/dpkg.cfg.d/unsafe-io \
    && apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl git build-essential jq ripgrep sqlite3 nodejs procps less file unzip \
    && rm -rf /var/lib/apt/lists/*
RUN pip install numpy pandas scipy matplotlib pytest pyyaml requests pillow sympy \
        scikit-learn networkx jinja2 tabulate
# Workspaces are copied in at build time, so git must trust every directory.
RUN git config --system user.email agent@example.com && git config --system user.name agent \
    && git config --system init.defaultBranch main \
    && git config --system --add safe.directory "*"
WORKDIR /work
CMD ["sleep", "infinity"]
