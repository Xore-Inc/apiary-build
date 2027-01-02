# Derived base image: ghcr.io/xore-inc/base-registry:3.1.4.
# The upstream image with its distribution's newer packages, and the same distribution
# release built again from its tag with the current Go (base-golang) and a newer x/net,
# with the build tag and version strings of upstream's Dockerfile; it replaces
# /bin/registry. Review trigger: a new registry release built with both.

FROM registry:3.1.4@sha256:638d463b27fba27db23aede408d3460dbf887a5062d5035d05cfeea5505df1e7 AS upstream

FROM ghcr.io/xore-inc/base-golang:1.27-alpine@sha256:a6c280c8b8565cfc44e31460eb4ffe0c0148175389933d3489dfce949a0cc50c AS build
# The commit the tag above names (annotated tag: the ^{} line of git ls-remote --tags). Update it
# together with the version; the clone below fails when the tag has moved to another commit.
ARG REGISTRY_VERSION=v3.1.4
ARG REGISTRY_COMMIT=fc2200e74c2adf7378c96147770e1c13f1fb286f
RUN apk add --no-cache git \
    && git clone --depth 1 --branch "${REGISTRY_VERSION}" https://github.com/distribution/distribution /src \
    && [ "$(git -C /src rev-parse HEAD)" = "${REGISTRY_COMMIT}" ]
WORKDIR /src
RUN go get golang.org/x/net@v0.65.0 \
    && go mod tidy \
    && go mod vendor \
    && pkg=github.com/distribution/distribution/v3 \
    && CGO_ENABLED=0 go build -trimpath -tags grpcnotrace \
        -ldflags="-s -w -X $pkg/version.version=${REGISTRY_VERSION#v} -X $pkg/version.revision=$(git rev-parse HEAD) -X $pkg/version.mainpkg=$pkg" \
        -o /out/registry ./cmd/registry \
    && /out/registry --version

FROM upstream
RUN apk --no-cache -U upgrade
COPY --from=build --chmod=0755 /out/registry /bin/registry
RUN registry --version
