# Derived base image (#3923): ghcr.io/xore-inc/base-ollama:0.40.26.
# Same image as the upstream ref below, with every Ubuntu fix applied at build
# time (login and passwd lag in the upstream image). The ollama binary and the
# bundled GPU runtimes are upstream's: 0.40.26 is built with a fixed Go, so no
# part of it needs a rebuild. The legacy ghidra ollama (0.34.4) is not derived:
# a version bump there is a model re-qualification (see its compose comment).
# See docs/CI-CD.md, "Derived base images".
FROM ollama/ollama:0.40.26@sha256:668c3d617fb5909328accbb74eb435e2fde5573a6b8227636c6d90fa0abf52b5

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get -y upgrade \
    && rm -rf /var/lib/apt/lists/*
